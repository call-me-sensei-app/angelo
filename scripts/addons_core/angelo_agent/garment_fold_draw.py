# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive 3D stylized cloth-fold sketch modal tool for Garment Studio.

Click points directly across any garment or sleeve mesh to sketch PEAK (cyan) and VALLEY (yellow)
fold lines with optional L/R mirroring, then press Enter to run the full polygon fold pipeline
(surface cut -> peak/valley shaping with optional avatar clearance -> auto-clean clamped bevel ->
``WeightedNormal (Face Area & Angle)`` -> ``Subdivision Surface``) in a single Undo step.
"""

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import canvas_rtl, input_policy, ui_tokens as tk, viewport_hud
from .cloth_refit_ops import check_writable_targets
from .garment_stylized_folds import apply_stylized_folds
from .ui_text import iface_, n_, rpt_
from .display_text import error_message

HUD_TITLE = n_("Stylized Fold Sketch — {role} ({strokes} strokes, depth {depth} mm, bevel {bevel} mm)")
HUD_HINT = n_("Click mesh · RMB/N: End Stroke · P/V: Peak/Valley · M: Mirror ({mirror}) · [/]: Depth · Backspace: Undo · Enter: Apply · Esc: Cancel")
HUD_ROLE_PEAK = n_("Peak")
HUD_ROLE_VALLEY = n_("Valley")
HUD_MIRROR_ON = n_("On")
HUD_MIRROR_OFF = n_("Off")


def _raycast_target_only(context, target, coord):
    """Raycast strictly against ``target`` in object space so background objects never steal clicks."""
    region, rv3d = context.region, context.region_data
    if region is None or rv3d is None or target is None:
        return None
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
    mw = target.matrix_world
    try:
        mw_inv = mw.inverted()
    except ValueError:
        return None
    orig_l = mw_inv @ origin
    dir_l = (mw_inv.to_3x3() @ direction).normalized()
    deps = context.evaluated_depsgraph_get()
    ev_target = target.evaluated_get(deps)
    hit, loc_l, _nrm_l, _idx = ev_target.ray_cast(orig_l, dir_l)
    if not hit:
        return None
    return mw @ Vector(loc_l)


def draw_fold_hud(op, context):
    """Theme-aware RTL-safe HUD pill showing active fold role (Peak/Valley), stroke count, depth, bevel, and hotkeys."""
    region = getattr(context, "region", None)
    if region is None:
        return
    role_txt = iface_(HUD_ROLE_PEAK if op._role == "PEAK" else HUD_ROLE_VALLEY)
    mirror_txt = iface_(HUD_MIRROR_ON if op._mirror else HUD_MIRROR_OFF)
    total = len(op._strokes) + (1 if len(op._current) >= 2 else 0)
    line1 = iface_(HUD_TITLE, role=role_txt, strokes=total, depth=round(op._depth_mm, 1), bevel=round(op.bevel_width_mm, 1))
    line2 = iface_(HUD_HINT, mirror=mirror_txt)
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(line1), canvas_rtl.visual(line2), accent_warn=(op._role == "VALLEY"))
    finally:
        canvas_rtl.end()


def _draw_fold_strokes_3d(op):
    all_strokes = list(op._strokes)
    if op._current:
        all_strokes.append({"role": op._role, "points": op._current})
    hover = getattr(op, "_hover", None)
    if not all_strokes and hover is None:
        return
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    prev_depth, prev_blend = gpu.state.depth_test_get(), gpu.state.blend_get()
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(2.0)
        gpu.state.point_size_set(7.5)
        shader.bind()
        pivot_x = float(op._pivot_x)
        with tk.themed():
            for st in all_strokes:
                pts = [tuple(p) for p in st["points"]]
                col = tk.TEAL if st["role"] == "PEAK" else tk.AMBER
                if len(pts) >= 2:
                    shader.uniform_float("color", col)
                    batch_for_shader(shader, "LINE_STRIP", {"pos": pts}).draw(shader)
                    if op._mirror:
                        m_pts = [(2.0 * pivot_x - p[0], p[1], p[2]) for p in pts]
                        shader.uniform_float("color", tk.alpha(tk.TEAL_HOVER, 0.55))
                        batch_for_shader(shader, "LINE_STRIP", {"pos": m_pts}).draw(shader)
                shader.uniform_float("color", col)
                batch_for_shader(shader, "POINTS", {"pos": pts}).draw(shader)
            if hover is not None:
                col = tk.TEAL if op._role == "PEAK" else tk.AMBER
                if op._current:
                    shader.uniform_float("color", col)
                    batch_for_shader(shader, "LINE_STRIP", {"pos": [tuple(op._current[-1]), tuple(hover)]}).draw(shader)
                shader.uniform_float("color", tk.TEXT)
                batch_for_shader(shader, "POINTS", {"pos": [tuple(hover)]}).draw(shader)
    finally:
        gpu.state.line_width_set(1.0)
        gpu.state.point_size_set(1.0)
        gpu.state.depth_test_set(prev_depth)
        gpu.state.blend_set(prev_blend)


class ANGELO_OT_garment_sketch_folds(bpy.types.Operator):
    bl_idname = "angelo.garment_sketch_folds"
    bl_label = "Sketch Stylized Cloth Folds"
    bl_description = "Sketch Peak (cyan) and Valley (yellow) fold lines across a garment mesh and build clean beveled planar folds"
    bl_options = {"REGISTER", "UNDO"}

    mirror_x: bpy.props.BoolProperty(name="Mirror L/R", default=False)
    depth_mm: bpy.props.FloatProperty(name="Fold Depth (mm)", default=10.0, min=1.0, max=40.0)
    bevel_width_mm: bpy.props.FloatProperty(name="Bevel Width (mm)", default=4.5, min=0.0, max=25.0)
    bake_game_normals: bpy.props.BoolProperty(name="Bake Game Normals", default=False)
    apply_subdiv_for_game: bpy.props.BoolProperty(name="Apply Subdiv for Game", default=False)

    def _cleanup(self, context=None):
        viewport_hud.clear_status(context)
        if getattr(self, "_h2d", None) is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._h2d, "WINDOW")
            self._h2d = None
        if getattr(self, "_h3d", None) is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._h3d, "WINDOW")
            self._h3d = None
        viewport_hud.tag_3d_redraw(context)

    def cancel(self, context):
        self._cleanup(context)

    def _commit_current_stroke(self):
        if len(self._current) >= 2:
            self._strokes.append({"role": self._role, "points": [tuple(p) for p in self._current]})
        self._current = []

    def invoke(self, context, _event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"ERROR"}, rpt_("Run Stylized Fold Sketch from a 3D Viewport"))
            return {"CANCELLED"}
        target = context.active_object
        if target is None or target.type != "MESH":
            self.report({"ERROR"}, rpt_("Select a garment mesh first"))
            return {"CANCELLED"}
        try:
            check_writable_targets([target])
        except ValueError as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}

        body = next(
            (o for o in context.selected_objects if o.type == "MESH" and o != target),
            None,
        )
        self._target = target
        self._body = body
        self._pivot_x = float(body.location.x) if body is not None else float(target.location.x)
        self._strokes = []
        self._current = []
        self._hover = None
        self._armed = False
        self._role = "PEAK"
        self._mirror = bool(self.mirror_x)
        self._depth_mm = float(self.depth_mm)
        self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_fold_strokes_3d, (self,), "WINDOW", "POST_VIEW")
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(draw_fold_hud, (self, context), "WINDOW", "POST_PIXEL")
        viewport_hud.set_status(context, iface_(HUD_HINT, mirror=iface_(HUD_MIRROR_ON if self._mirror else HUD_MIRROR_OFF)))
        context.window_manager.modal_handler_add(self)
        viewport_hud.tag_3d_redraw(context)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type in viewport_hud.NAV_EVENTS or input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if context.area:
            context.area.tag_redraw()
        if event.type == "ESC" and event.value == "PRESS":
            self._cleanup(context)
            return {"CANCELLED"}
        if event.type == "RIGHTMOUSE" and event.value == "PRESS":
            if self._current:
                self._commit_current_stroke()
                return {"RUNNING_MODAL"}
            self._cleanup(context)
            return {"CANCELLED"}
        if event.type == "MOUSEMOVE":
            self._hover = _raycast_target_only(context, self._target, (event.mouse_region_x, event.mouse_region_y))
            return {"PASS_THROUGH"}
        if event.type == "P" and event.value == "PRESS":
            self._commit_current_stroke()
            self._role = "PEAK"
            return {"RUNNING_MODAL"}
        if event.type == "V" and event.value == "PRESS":
            self._commit_current_stroke()
            self._role = "VALLEY"
            return {"RUNNING_MODAL"}
        if event.type == "TAB" and event.value == "PRESS":
            self._commit_current_stroke()
            self._role = "VALLEY" if self._role == "PEAK" else "PEAK"
            return {"RUNNING_MODAL"}
        if event.type == "N" and event.value == "PRESS":
            self._commit_current_stroke()
            return {"RUNNING_MODAL"}
        if event.type == "M" and event.value == "PRESS":
            self._mirror = not self._mirror
            viewport_hud.set_status(context, iface_(HUD_HINT, mirror=iface_(HUD_MIRROR_ON if self._mirror else HUD_MIRROR_OFF)))
            return {"RUNNING_MODAL"}
        if event.type == "LEFT_BRACKET" and event.value == "PRESS":
            self._depth_mm = max(1.0, self._depth_mm - 2.0)
            return {"RUNNING_MODAL"}
        if event.type == "RIGHT_BRACKET" and event.value == "PRESS":
            self._depth_mm = min(40.0, self._depth_mm + 2.0)
            return {"RUNNING_MODAL"}
        if event.type == "BACK_SPACE" and event.value == "PRESS":
            if self._current:
                self._current.pop()
            elif self._strokes:
                self._strokes.pop()
            return {"RUNNING_MODAL"}
        if event.type in {"LEFTMOUSE", "MOUSEMOVE"}:
            self._armed = True
        if event.type in {"RET", "NUMPAD_ENTER", "SPACE"} and event.value == "PRESS":
            if not getattr(self, "_armed", False):
                return {"RUNNING_MODAL"}
            self._cleanup(context)
            self._commit_current_stroke()
            if not self._strokes:
                self.report({"WARNING"}, rpt_("Sketch at least one fold stroke (2+ points) before applying"))
                return {"CANCELLED"}
            try:
                rec = apply_stylized_folds(
                    self._target,
                    mode="SKETCH_CUT",
                    body_obj=self._body,
                    strokes=self._strokes,
                    mirror_x=self._mirror,
                    peak_offset_mm=self._depth_mm,
                    valley_offset_mm=self._depth_mm * 0.8,
                    bevel_width_mm=self.bevel_width_mm,
                    bake_game_normals=self.bake_game_normals,
                    apply_subdiv_for_game=self.apply_subdiv_for_game,
                    scene=context.scene,
                    view_layer=context.view_layer,
                )
            except (ValueError, RuntimeError) as err:
                self.report({"ERROR"}, error_message(err))
                return {"CANCELLED"}
            context.view_layer.update()
            self.report(
                {"INFO"},
                rpt_(
                    "Applied stylized folds to '{name}': {cuts} cut edges, {bevels} beveled faces",
                    name=self._target.name, cuts=rec["cut_edges"], bevels=rec["beveled_faces"],
                ),
            )
            return {"FINISHED"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            pt = _raycast_target_only(context, self._target, (event.mouse_region_x, event.mouse_region_y))
            if pt is not None:
                self._current.append(pt)
                self._hover = pt
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


CLASSES = (ANGELO_OT_garment_sketch_folds,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
