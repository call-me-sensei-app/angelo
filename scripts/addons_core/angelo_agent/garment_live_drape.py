# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live XPBD garment drape with Grab, Smooth and Pin. Enter commits and Esc restores the mesh."""

import math
import time

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import canvas_rtl, card_scene, input_policy, ui_tokens as tk, viewport_hud
from .cloth_refit_ops import check_writable_targets
from .deformable_solver_colliders import _resolve_sim_target_and_colliders
from .display_text import error_message
from .garment_live_drape_sim import (  # noqa: F401  (re-exported for callers/tests)
    LiveDrapeSession,
    _extract_cloth_topology,
    _xpbd_project,
    build_force_grab_patch,
)
from .ui_text import iface_, n_, rpt_

HUD_TITLE = n_("Live Drape ({engine}) · {mode} · Force:{force} · Stretch:{stretch}% · R:{rad} mm · {sim} · Pins:{pins}")
HUD_HINT = n_("Drag: Grab · Shift: Smooth · P: Pin · W: Wind · R: Redrape · G/F/S/C/K: Toggles · ±/0: Force · []: Radius · Space: Pause · Enter/Esc")
HUD_ON = n_("On")
HUD_OFF = n_("Off")
HUD_RUNNING = n_("Running")
HUD_GATHERING = n_("Gathering {gap:.1f} mm")
HUD_SETTLED = n_("Settled · Idle")
HUD_PAUSED = n_("Paused")
HUD_MODE_GRAB = n_("Grab")
HUD_MODE_SMOOTH = n_("Smooth")
HUD_MODE_PASS = n_("Pass-Through")
HUD_FORCE_CAP = n_("Cap {cap:.1f} N")
HUD_FORCE_LIVE = n_("{cur:.2f}/{cap:.1f} N")
HUD_FORCE_FREE = n_("{cur:.2f} N (Free)")
HUD_FORCE_UNCAP = n_("Uncapped")

_FORCE_PRESETS_N = (0.5, 1.0, 2.0, 3.5, 5.0, 10.0)


def _draw_drape_hud(op, context):
    region, s = getattr(context, "region", None), getattr(op, "_session", None)
    if region is None or s is None:
        return
    mlbl = iface_({"PASS": HUD_MODE_PASS, "SMOOTH": HUD_MODE_SMOOTH}.get(getattr(op, "_ui_mode", "GRAB"), HUD_MODE_GRAB))
    cap = float(getattr(s, "grab_max_force_n", 2.0))
    if s.grab_active:
        force_str = iface_(HUD_FORCE_LIVE, cur=float(s.grab_force_n), cap=cap) if cap > 0.0 else iface_(HUD_FORCE_FREE, cur=float(s.grab_force_n))
    else:
        force_str = iface_(HUD_FORCE_CAP, cap=cap) if cap > 0.0 else iface_(HUD_FORCE_UNCAP)
    stretch_pct = max(0.0, (float(getattr(s, "p95_stretch_ratio", 1.0)) - 1.0) * 100.0)
    if getattr(op, "_paused", False):
        sim_str = iface_(HUD_PAUSED)
    elif getattr(s, "_sew_ramp", None) is not None:
        sim_str = iface_(HUD_GATHERING, gap=float(getattr(s, "_sew_ramp_gap_mm", 0.0)))
    elif getattr(s, "is_sleeping", False):
        sim_str = iface_(HUD_SETTLED)
    else:
        sim_str = iface_(HUD_RUNNING)
    title = iface_(HUD_TITLE, engine=s.engine_label, mode=mlbl, force=force_str,
                   stretch=f"{stretch_pct:.1f}", rad=int(round(op._radius_m * 1000.0)),
                   sim=sim_str,
                   pins=len(s.pinned))
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(title), canvas_rtl.visual(iface_(HUD_HINT)), accent_warn=bool(getattr(op, "_paused", False) or getattr(s, "grab_saturated", False)))
    finally:
        canvas_rtl.end()


def _draw_drape_pins_3d(op):
    if (sess := getattr(op, "_session", None)) is None:
        return
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    prev_depth, prev_blend = gpu.state.depth_test_get(), gpu.state.blend_get()
    try:
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("NONE")
        shader.bind()
        with tk.themed():
            if pts := [tuple(float(v) for v in sess.pos[i]) for i in sess.pinned if 0 <= i < len(sess.pos)]:
                gpu.state.point_size_set(9.0)
                shader.uniform_float("color", tk.AMBER)
                batch_for_shader(shader, "POINTS", {"pos": pts}).draw(shader)
            if sess.grab_active and sess.grab_point is not None:
                gp = tuple(float(v) for v in sess.grab_point)
                gt = tuple(float(v) for v in sess.grab_target) if sess.grab_target is not None else gp
                sat = bool(sess.grab_saturated)
                # Force-tether line from cloth handle to cursor target (turns magenta when saturated at force cap).
                gpu.state.line_width_set(2.4 if sat else 1.8)
                shader.uniform_float("color", (0.96, 0.24, 0.74, 0.92) if sat else tk.TEAL)
                batch_for_shader(shader, "LINES", {"pos": [gp, gt]}).draw(shader)
                # Magenta grab marker directly on the cloth surface pinch point.
                gpu.state.point_size_set(11.5)
                shader.uniform_float("color", (0.96, 0.24, 0.74, 0.98))
                batch_for_shader(shader, "POINTS", {"pos": [gp]}).draw(shader)
                # Crisp white cursor target dot showing separation when force limit holds cloth back.
                gpu.state.point_size_set(6.5)
                shader.uniform_float("color", (0.96, 0.98, 1.0, 0.95))
                batch_for_shader(shader, "POINTS", {"pos": [gt]}).draw(shader)
            else:
                center = getattr(op, "_grab_anchor", None) if getattr(op, "_dragging", False) else getattr(op, "_hover_pt", None)
                if center is not None:
                    c, n = Vector(center), Vector(getattr(op, "_hover_nrm", (0.0, 0.0, 1.0)))
                    n = n.normalized() if n.length > 1e-6 else Vector((0.0, 0.0, 1.0))
                    ref = Vector((0.0, 0.0, 1.0)) if abs(n.z) < 0.9 else Vector((1.0, 0.0, 0.0))
                    u = (ref - n * ref.dot(n)).normalized()
                    v, r = n.cross(u).normalized(), float(getattr(op, "_radius_m", 0.035))
                    ring = [tuple(c + (u * math.cos(math.tau * k / 32) + v * math.sin(math.tau * k / 32)) * r) for k in range(33)]
                    gpu.state.line_width_set(2.0)
                    shader.uniform_float("color", {"PASS": tk.AMBER, "SMOOTH": tk.TEAL_HOVER}.get(getattr(op, "_ui_mode", "GRAB"), tk.TEAL))
                    batch_for_shader(shader, "LINE_STRIP", {"pos": ring}).draw(shader)
    finally:
        for fn, val in ((gpu.state.line_width_set, 1.0), (gpu.state.point_size_set, 1.0),
                        (gpu.state.depth_test_set, prev_depth), (gpu.state.blend_set, prev_blend)):
            fn(val)


class ANGELO_OT_garment_live_drape(bpy.types.Operator):
    """Interactive live GPU/XPBD cloth drape with force-limited Grab, Smooth brush, and Pin locking"""
    bl_idname = "angelo.garment_live_drape"
    bl_label = "Live Interactive Cloth Drape"
    bl_description = "Interactively drape, grab with a force limit (default 2 N), smooth, and pin cloth with live real-time physics"
    bl_options = {"REGISTER", "UNDO"}
    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Body", default="")
    fabric_preset: bpy.props.StringProperty(name="Fabric Preset", default="AUTO", options={"SKIP_SAVE"})
    clearance_mm: bpy.props.FloatProperty(name="Body Clearance (mm)", default=3.5, min=0.5, max=20.0)
    grab_max_force_n: bpy.props.FloatProperty(name="Grab Force Limit (N)", default=2.0, min=0.0, max=50.0)
    stiffness: bpy.props.FloatProperty(name="Stiffness", default=0.5, min=0.0, max=1.0)
    creases: bpy.props.FloatProperty(name="Creases", default=0.5, min=0.0, max=1.0)
    wind_speed: bpy.props.FloatProperty(name="Wind Speed", default=0.0, min=0.0, max=1.0)
    wind_dir: bpy.props.StringProperty(name="Wind Direction", default="FRONT")
    unbutton_top: bpy.props.IntProperty(name="Unbutton Top", default=0, min=0, max=7)

    def _cleanup(self, context):
        viewport_hud.clear_status(context)
        if getattr(self, "_timer", None) is not None:
            context.window_manager.event_timer_remove(self._timer); self._timer = None
        for attr in ("_h2d", "_h3d"):
            if (h := getattr(self, attr, None)) is not None:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW"); setattr(self, attr, None)
        if getattr(self, "_session", None) is not None: self._session.close()
        viewport_hud.tag_3d_redraw(context)

    def cancel(self, context):
        try:
            if getattr(self, "_session", None) is not None:
                self._session.restore_initial()
        finally:
            self._cleanup(context)

    def _abort_on_error(self, context, err):
        try:
            if getattr(self, "_session", None) is not None:
                self._session.restore_initial()
        except Exception:
            pass
        finally:
            self._cleanup(context)
        self.report({"ERROR"}, error_message(err))
        return {"CANCELLED"}

    def _ray_hit(self, context, event, depth_ref=None):
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None:
            return None, None
        coord = (event.mouse_region_x, event.mouse_region_y)
        if depth_ref is not None:
            return view3d_utils.region_2d_to_location_3d(region, rv3d, coord, Vector(depth_ref)), None
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
        mw, mw_inv = self._session.garment.matrix_world, self._session.garment.matrix_world.inverted()
        hit, loc_l, nrm_l, _f = self._session.garment.ray_cast(mw_inv @ origin, (mw_inv.to_3x3() @ direction).normalized())
        return (mw @ Vector(loc_l), (mw.to_3x3() @ Vector(nrm_l)).normalized()) if hit else (None, None)

    def invoke(self, context, _event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"ERROR"}, rpt_("Run Live Cloth Drape from a 3D Viewport"))
            return {"CANCELLED"}
        try:
            _, _, layer, garment, surfaces = _resolve_sim_target_and_colliders(context, self.garment_name, body_name=self.body_name)
            check_writable_targets([garment])
            clearance = self.clearance_mm if self.properties.is_property_set("clearance_mm") else None
            self._session = LiveDrapeSession(
                garment, surfaces[0] if surfaces else None, obstacles=surfaces[1:],
                depsgraph=getattr(layer, "depsgraph", None), fabric_preset=self.fabric_preset,
                clearance_mm=clearance, grab_max_force_n=self.grab_max_force_n,
            )
            if self.properties.is_property_set("stiffness") or self.properties.is_property_set("creases"):
                self._session.set_macro_fabric(self.stiffness, self.creases)
            if float(self.wind_speed) > 1e-4:
                self._session.set_wind(self.wind_speed, self.wind_dir)
            if int(self.unbutton_top) > 0:
                self._session.set_unbutton_count(self.unbutton_top)
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        self._radius_m, self._dragging, self._drag_mode, self._ui_mode = 0.035, False, "GRAB", "GRAB"
        self._max_force_n = max(0.0, float(self.grab_max_force_n))
        self._grab_anchor, self._hover_pt, self._hover_nrm, self._paused = None, None, Vector((0.0, 0.0, 1.0)), False
        self._armed = False
        try:
            self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_drape_pins_3d, (self,), "WINDOW", "POST_VIEW")
            self._h2d = bpy.types.SpaceView3D.draw_handler_add(_draw_drape_hud, (self, context), "WINDOW", "POST_PIXEL")
            self._timer = context.window_manager.event_timer_add(1.0 / 60.0, window=context.window)
            self._last_step_t = time.monotonic()
            viewport_hud.set_status(context, iface_(HUD_HINT))
            context.window_manager.modal_handler_add(self)
            viewport_hud.tag_3d_redraw(context)
        except Exception as err:
            return self._abort_on_error(context, err)
        return {"RUNNING_MODAL"}

    def _ui_mode_for(self, event, fallback=None):
        return "PASS" if event.alt else (fallback if fallback is not None else ("SMOOTH" if event.shift else "GRAB"))

    def modal(self, context, event):
        if event.type == "TIMER":
            ev_timer = getattr(event, "timer", None)
            if ev_timer is not None and ev_timer is not self._timer:
                return {"PASS_THROUGH"}
            now_t = time.monotonic()
            if (now_t - getattr(self, "_last_step_t", 0.0)) < (1.0 / 90.0):
                return {"PASS_THROUGH"}
            self._last_step_t = now_t
            if not self._paused:
                self._tick = getattr(self, "_tick", 0) + 1
                s = self._session
                was_sleeping = bool(getattr(s, "is_sleeping", False))
                try:
                    if self._tick % 4 == 0 and s.body is not None:
                        s.refresh_colliders(context.evaluated_depsgraph_get())
                    if not getattr(s, "is_settled_idle", False):
                        s.step(dt=1.0 / 60.0, substeps=3)
                    now_sleeping = bool(getattr(s, "is_sleeping", False))
                    if not (was_sleeping and now_sleeping):
                        s.write_to_mesh()
                        if context.area:
                            context.area.tag_redraw()
                    if s.recording and s.recorded_frames < 120:
                        s.record_frame_shape_key()
                except Exception as err:
                    return self._abort_on_error(context, err)
            return {"PASS_THROUGH"}
        if event.type in viewport_hud.NAV_EVENTS or input_policy.overlay_passes(event, context.window_manager):
            if event.type == "WINDOW_DEACTIVATE" and self._dragging:
                try:
                    self._session.end_grab()
                    self._dragging, self._session.pass_through, self._grab_anchor = False, False, None
                except Exception as err:
                    return self._abort_on_error(context, err)
            return {"PASS_THROUGH"}
        if context.area:
            context.area.tag_redraw()
        if event.type == "ESC" and event.value == "PRESS":
            self.cancel(context); return {"CANCELLED"}
        if event.type in {"LEFTMOUSE", "MOUSEMOVE"}: self._armed = True
        if event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            if not getattr(self, "_armed", False): return {"RUNNING_MODAL"}
            try:
                self._session.write_to_mesh()
            except Exception as err:
                return self._abort_on_error(context, err)
            self._cleanup(context)
            self.report({"INFO"}, rpt_("Committed live cloth drape on '{name}'", name=self._session.garment.name))
            return {"FINISHED"}
        try:
            if event.value == "PRESS":
                t, s = event.type, self._session
                if t == "SPACE":
                    self._paused = not self._paused
                    return {"RUNNING_MODAL"}
                if t == "W":
                    nxt = 0.0 if float(getattr(s, "wind_speed", 0.0)) > 0.05 else 0.65
                    s.set_wind(nxt, getattr(s, "wind_dir", "FRONT"))
                    return {"RUNNING_MODAL"}
                if t == "R":
                    s.redrape()
                    return {"RUNNING_MODAL"}
                if t in {"G", "F", "K", "S", "C"}:
                    attr = {"G": "gravity_on", "F": "floor_on", "K": "recording", "S": "strengthen_on", "C": "crossing_repair"}[t]
                    setattr(s, attr, not getattr(s, attr))
                    s.wake_idle()
                    return {"RUNNING_MODAL"}
                if t in {"MINUS", "NUMPAD_MINUS", "EQUAL", "PLUS", "NUMPAD_PLUS"}:
                    cur = float(s.grab_max_force_n)
                    if t in {"MINUS", "NUMPAD_MINUS"}:
                        lower = [v for v in _FORCE_PRESETS_N if v < cur - 1e-4]
                        self._max_force_n = lower[-1] if lower else _FORCE_PRESETS_N[0]
                    else:
                        higher = [v for v in _FORCE_PRESETS_N if v > cur + 1e-4]
                        self._max_force_n = higher[0] if higher else _FORCE_PRESETS_N[-1]
                    s.grab_max_force_n = self._max_force_n
                    if s.grab_active and s.grab_target is not None:
                        s.update_grab_target(s.grab_target, max_force_n=self._max_force_n)
                    return {"RUNNING_MODAL"}
                if t in {"ZERO", "NUMPAD_0"}:
                    self._max_force_n = 0.0 if s.grab_max_force_n > 0.0 else 2.0
                    s.grab_max_force_n = self._max_force_n
                    if s.grab_active and s.grab_target is not None:
                        s.update_grab_target(s.grab_target, max_force_n=self._max_force_n)
                    return {"RUNNING_MODAL"}
                if t in {"LEFT_BRACKET", "RIGHT_BRACKET"}:
                    self._radius_m = max(0.0, self._radius_m - 0.015) if t == "LEFT_BRACKET" else min(0.25, self._radius_m + 0.015)
                    return {"RUNNING_MODAL"}
                if t == "P":
                    hit, _n = self._ray_hit(context, event)
                    if hit is not None and (idx := s.nearest_vertex(hit, max_dist=max(0.04, self._radius_m))) >= 0:
                        s.toggle_pin(idx)
                    return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                hit, nrm = self._ray_hit(context, event)
                if hit is not None:
                    self._dragging, self._drag_mode = True, ("SMOOTH" if event.shift else "GRAB")
                    self._session.pass_through, self._ui_mode = bool(event.alt), self._ui_mode_for(event, self._drag_mode)
                    self._grab_anchor = (float(hit.x), float(hit.y), float(hit.z))
                    self._hover_nrm = nrm if nrm is not None else self._hover_nrm
                    if self._drag_mode == "GRAB":
                        self._session.begin_grab(self._grab_anchor, radius_m=self._radius_m, max_force_n=self._max_force_n)
                    return {"RUNNING_MODAL"}
            elif event.type == "LEFTMOUSE" and event.value == "RELEASE" and self._dragging:
                self._session.end_grab()
                self._dragging, self._session.pass_through, self._grab_anchor = False, False, None
                self._ui_mode = self._ui_mode_for(event)
                return {"RUNNING_MODAL"}
            if event.type == "MOUSEMOVE":
                self._ui_mode = self._ui_mode_for(event)
                if self._dragging and self._grab_anchor is not None:
                    if (cur := self._ray_hit(context, event, depth_ref=self._grab_anchor)[0]) is not None:
                        cur_t = (float(cur.x), float(cur.y), float(cur.z))
                        if self._drag_mode == "SMOOTH":
                            self._session.step(dt=1.0 / 60.0, substeps=2, smooth_center=cur_t, smooth_radius_m=max(0.04, self._radius_m))
                            self._session.write_to_mesh()
                        else:
                            self._session.update_grab_target(cur_t, max_force_n=self._max_force_n)
                            self._grab_anchor = cur_t
                            if self._paused:
                                self._session.step(dt=1.0 / 60.0, substeps=2)
                                self._session.write_to_mesh()
                    return {"RUNNING_MODAL"}
                hit, nrm = self._ray_hit(context, event)
                self._hover_pt = (float(hit.x), float(hit.y), float(hit.z)) if hit is not None else None
                self._hover_nrm = nrm if nrm is not None else self._hover_nrm
        except Exception as err:
            return self._abort_on_error(context, err)
        return {"PASS_THROUGH"}
