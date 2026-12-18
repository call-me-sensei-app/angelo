# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive 6-mode Foliage Brush modal operator (Paint, Erase, Single, Fill, Select, Reapply).

Runs live alongside the docked ``Foliage`` sidebar (passes events through over the UI region) and uses
Angelo's C++ ``_bpy._angelo_scatter_paint`` SpacingGrid + batched raycaster for interactive 100k+ strokes.
"""

import math

import bpy
import numpy as np

from . import foliage_brush_draw, foliage_spec, foliage_stroke, foliage_system, input_policy
from . import scatter_paint, scatter_paint_ui, scatter_spec, scatter_system
from .ui_text import iface_, n_

STATUS_PAINT = n_("{tool} | 1-6: tool | Ctrl: erase | Shift: reapply | F: size | [ ]: size | Tab: species | Esc: done")
STATUS_SINGLE = n_("Single | Drag: yaw & scale | Alt/Shift+Wheel: preset | Tab: species | 1-6: tool | Esc: done")
STATUS_SELECT = n_("Select | Click/Lasso | Shift: add | Ctrl: sub | G/R/S: transform | X: delete | A: all | Esc: done")
STATUS_FILL = n_("Fill | Click surface to fill checked species | 1-6: tool | Esc: done")
NO_SPECIES_WARN = n_("Enable at least one species in the Foliage palette first")
_ACTIVE = [None]
_STOP_REQUESTED = [False]

paint_multi_species_dab = foliage_stroke.paint_multi_species_dab
erase_dab = foliage_stroke.erase_dab


def is_painting():
    return _ACTIVE[0] is not None


def request_stop():
    _STOP_REQUESTED[0] = True


class ANGELO_OT_foliage_brush(bpy.types.Operator):
    """Interactive 6-mode Foliage Brush: Paint, Erase, Single, Fill, Select and Reapply"""
    bl_idname = "angelo.foliage_brush"
    bl_label = "Foliage Brush"
    bl_description = "Paint, erase, stamp, fill, select or reapply foliage instances in the 3D Viewport"
    bl_options = {"REGISTER"}

    system: bpy.props.StringProperty(name="System", default="", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and context.area is not None and context.area.type == "VIEW_3D"

    def settings(self, context):
        return context.window_manager.angelo_foliage_studio

    def system_now(self, view_layer=None):
        pool = view_layer.objects if view_layer is not None else bpy.data.objects
        return next((obj for obj in pool if obj.session_uid == self.system_uid), None)

    def effective_mode(self, settings):
        return self.held_mode or settings.tool

    def single_species_index(self, palette):
        if not palette:
            return None
        idx = int(getattr(bpy.context.window_manager.angelo_foliage_studio, "active_species", 0))
        if 0 <= idx < len(palette) and palette[idx].get("enabled", True):
            return idx
        return next((i for i, sp in enumerate(palette) if sp.get("enabled", True)), None)

    def current_world_radius(self, context, center):
        settings = self.settings(context)
        if settings.use_world_radius:
            return float(settings.radius_m)
        return max(0.05, scatter_paint_ui.surface_radius(
            context.region, context.region_data, int(settings.radius_px), center))

    def _screen_circle(self, context, settings):
        if settings.use_world_radius or self.pointer is None:
            return None
        r, v = context.region, context.region_data
        return (v.perspective_matrix, r.width, r.height, self.pointer[0], self.pointer[1], int(settings.radius_px))

    def invoke(self, context, event):
        if _ACTIVE[0] is not None:
            _STOP_REQUESTED[0] = True
            return {"CANCELLED"}
        system = bpy.data.objects.get(self.system) if self.system else foliage_system.find_target_system(context)
        if system is None:
            self.report({"WARNING"}, iface_("Add at least one plant object to the Foliage palette first"))
            return {"CANCELLED"}
        if not scatter_paint_ui._in_view_layer(system, context.view_layer):
            self.report({"WARNING"}, iface_("Foliage system is not in the active view layer"))
            return {"CANCELLED"}
        try:
            scatter_paint.check(system)
        except scatter_spec.ScatterError as err:
            self.report({"ERROR"}, scatter_spec.shown(err))
            return {"CANCELLED"}
        _STOP_REQUESTED[0] = False
        self.system_uid, self.region_uid = system.session_uid, context.region.session_uid
        self.scene_uid, self.view_layer_name = context.scene.session_uid, context.view_layer.name
        self.pointer = (float(event.mouse_region_x), float(event.mouse_region_y))
        self.hover_hit = self.stroke = self.held_mode = self.last_world = self.last_pointer = None
        self.reapply_dragging = self.reapply_changed = self.single_dragging = self.xform_changed = False
        self.rng = np.random.default_rng()
        self.single_anchor = self.single_start_px = self.single_preset_yaw = self.single_preset_scale = None
        self.single_base_yaw = self.single_yaw = self.xform_yaw = 0.0
        self.single_base_scale = self.single_scale = self.xform_scale = 1.0
        self.lasso_points = []
        self.xform_mode = self.xform_snap = self.xform_start_px = self.xform_last_hit = self.xform_anchor = None
        self.xform_delta = np.zeros(3, dtype=np.float64)
        self.radial_mode = self.radial_center = self.radial_orig = None
        self._h3d = bpy.types.SpaceView3D.draw_handler_add(
            foliage_brush_draw.draw_view_3d, (self,), "WINDOW", "POST_VIEW")
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(
            foliage_brush_draw.draw_pixel_2d, (self,), "WINDOW", "POST_PIXEL")
        context.window_manager.modal_handler_add(self)
        _ACTIVE[0] = self
        self._status(context)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _status(self, context):
        mode = self.effective_mode(self.settings(context))
        if mode == "SINGLE":
            text = iface_(STATUS_SINGLE)
        elif mode == "SELECT":
            text = iface_(STATUS_SELECT)
        elif mode == "FILL":
            text = iface_(STATUS_FILL)
        else:
            text = iface_(STATUS_PAINT, tool=iface_(foliage_brush_draw.TOOL_LABELS.get(mode, mode)))
        context.workspace.status_text_set(text)

    def _cancel_xform(self, system):
        if self.xform_mode is not None and self.xform_snap is not None and system is not None:
            try:
                foliage_system.restore_snapshot(system, self.xform_snap)
            except (ReferenceError, RuntimeError, scatter_spec.ScatterError):
                pass
        self.xform_mode = self.xform_snap = None
        self.xform_changed = False

    def _cancel_radial(self, context):
        if self.radial_mode is not None and self.radial_orig is not None:
            settings = self.settings(context)
            if self.radial_mode == "SIZE":
                settings.radius_m, settings.radius_px = self.radial_orig
            elif self.radial_mode == "DENSITY":
                settings.density = self.radial_orig
        self.radial_mode = self.radial_center = self.radial_orig = None

    def cancel(self, context):
        self._teardown(context)

    def _teardown(self, context):
        self._cancel_xform(self.system_now(getattr(context, "view_layer", None)))
        self._cancel_radial(context)
        if self.stroke is not None:
            try:
                self.stroke.end()
            except (ReferenceError, RuntimeError):
                pass
            self.stroke = None
        self.reapply_dragging = self.single_dragging = False
        self.single_anchor = None
        self.lasso_points = []
        for attr in ("_h3d", "_h2d"):
            h = getattr(self, attr, None)
            if h is not None:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
                setattr(self, attr, None)
        if _ACTIVE[0] is self:
            _ACTIVE[0] = None
        _STOP_REQUESTED[0] = False
        if getattr(context, "workspace", None) is not None:
            context.workspace.status_text_set(None)
        if getattr(context, "area", None) is not None:
            context.area.tag_redraw()

    def _context_gone(self, context, system):
        if (_STOP_REQUESTED[0] or context.mode != "OBJECT" or context.area is None or context.region is None
                or context.region.session_uid != self.region_uid
                or context.scene is None or context.scene.session_uid != self.scene_uid
                or context.view_layer is None or context.view_layer.name != self.view_layer_name):
            return True
        return system is None or scatter_system.modifier(system) is None or not scatter_paint_ui._in_view_layer(
            system, context.view_layer)

    def _begin_stroke(self, context, system, event):
        settings = self.settings(context)
        self.held_mode = (("ERASE" if event.ctrl else ("REAPPLY" if event.shift else None))
                          if settings.tool in {"PAINT", "ERASE", "REAPPLY"} else None)
        mode = self.effective_mode(settings)
        palette = foliage_system.read_palette(system)
        if mode in {"PAINT", "ERASE"}:
            if mode == "PAINT" and not foliage_spec.mix_shares(palette):
                self.report({"WARNING"}, iface_(NO_SPECIES_WARN))
                self.held_mode = None
                return
            first = next((i for i, sp in enumerate(palette) if sp.get("enabled", True)), 0)
            self.stroke = foliage_stroke.open_stroke(
                system, first, int(self.rng.integers(0, 2 ** 31)),
                keep_apart=bool(settings.keep_apart), spacing_pct=float(settings.spacing_pct))
            self.stroke.view = context.space_data
            self.last_pointer = self.pointer
            self._run_dab(context, system, fresh=True)
        elif mode == "REAPPLY":
            self.reapply_dragging, self.reapply_changed, self.last_pointer = True, False, self.pointer
            self._run_dab(context, system, fresh=True)
        elif mode == "SINGLE" and self.hover_hit is not None:
            idx = self.single_species_index(palette)
            if idx is None:
                self.report({"WARNING"}, iface_(NO_SPECIES_WARN))
                return
            sp = palette[idx]
            self.single_dragging, self.single_anchor, self.single_start_px = True, self.hover_hit, self.pointer
            self.single_base_scale = (self.single_preset_scale if self.single_preset_scale is not None
                                      else 0.5 * (sp["scale_min"] + sp["scale_max"]))
            self.single_base_yaw = (self.single_preset_yaw if self.single_preset_yaw is not None
                                    else (float(self.rng.uniform(0.0, 2.0 * math.pi)) if sp["yaw"] else 0.0))
            self.single_scale, self.single_yaw = self.single_base_scale, self.single_base_yaw
        elif mode == "FILL":
            surface = scatter_system.get_input(system, "Surface")
            density = float(settings.density) if settings.use_brush_density else None
            res = foliage_system.fill_surface(
                context, system, surface, density_override=density, seed=int(self.rng.integers(0, 2 ** 31)),
                keep_apart=bool(settings.keep_apart), spacing_pct=float(settings.spacing_pct),
                strength=float(settings.strength))
            if res["placed"] > 0:
                bpy.ops.ed.undo_push(message="Foliage Fill")  # i18n: undo history entry, named in English
        elif mode == "SELECT":
            self.lasso_points = [self.pointer]

    def _run_dab(self, context, system, fresh=False):
        if self.hover_hit is None:
            return
        center, normal = self.hover_hit
        settings = self.settings(context)
        radius_m = self.current_world_radius(context, center)
        if not fresh and self.last_world is not None:
            if float(np.linalg.norm(center - self.last_world)) < max(radius_m * scatter_paint.DAB_SPACING, 0.02):
                return
        self.last_world = center.copy()
        palette = foliage_system.read_palette(system)
        mode = self.effective_mode(settings)
        planes = (np.array(context.region_data.clip_planes, dtype=np.float64)[:4]
                  if scatter_paint_ui.clipping_enabled(context.region_data, context.space_data) else None)
        screen = self._screen_circle(context, settings)
        if mode == "PAINT":
            foliage_stroke.paint_multi_species_dab(
                context, self.stroke, system, palette, center, normal, radius_m,
                density=float(settings.density), use_brush_density=bool(settings.use_brush_density),
                strength=float(settings.strength), hardness=float(settings.hardness),
                surface_filter=settings.surface_filter, rng=self.rng, fresh=fresh,
                view=context.space_data, rv3d=context.region_data)
        elif mode == "ERASE":
            foliage_stroke.erase_dab(
                self.stroke, system, palette, center, radius_m, strength=float(settings.strength),
                hardness=float(settings.hardness), every_layer=bool(settings.every_layer),
                erase_target_density=float(settings.erase_target_density), clip_planes=planes, screen_circle=screen)
        elif mode == "REAPPLY":
            # Never hold an open C++ SpacingGrid across reapply_in_sphere's Python coordinate mutations.
            layers = None if settings.every_layer else [i for i, sp in enumerate(palette) if sp.get("enabled", True)]
            if settings.reapply_smooth:
                with foliage_stroke.open_stroke(
                        system, layers[0] if layers else 0, int(self.rng.integers(0, 2 ** 31)),
                        keep_apart=bool(settings.keep_apart), spacing_pct=float(settings.spacing_pct)) as st:
                    b = scatter_paint.Brush("SMOOTH", float(settings.strength), float(settings.hardness),
                                            float(settings.relax), every_layer=bool(settings.every_layer))
                    if st.remove(center, radius_m, b, clip_planes=planes, screen_circle=screen):
                        self.reapply_changed = True
            if settings.reapply_scale or settings.reapply_rotation or settings.reapply_z_offset:
                n = foliage_system.reapply_in_sphere(
                    context, system, center, radius_m, strength=float(settings.strength),
                    do_scale=bool(settings.reapply_scale), do_rotation=bool(settings.reapply_rotation),
                    do_z_offset=bool(settings.reapply_z_offset), target_layers=layers,
                    seed=int(self.rng.integers(0, 2 ** 31)), view=context.space_data,
                    surface_filter=settings.surface_filter, clip_planes=planes)
                if n > 0:
                    self.reapply_changed = True

    def _dabs_to_pointer(self, context, system, excluded):
        step_px = max(float(self.settings(context).radius_px) * scatter_paint.DAB_SPACING, 4.0)
        target = np.array(self.pointer, dtype=np.float64)
        if self.last_pointer is None:
            self.hover_hit = foliage_stroke.cast_center(context, self.pointer, excluded, context.space_data)
            self.last_pointer = self.pointer
            self._run_dab(context, system, fresh=True)
            return
        start = np.array(self.last_pointer, dtype=np.float64)
        steps = max(1, int(float(np.linalg.norm(target - start)) // step_px))
        for k in range(1, steps + 1):
            pt = tuple(start + (target - start) * (k / steps))
            self.pointer = pt
            self.hover_hit = foliage_stroke.cast_center(context, pt, excluded, context.space_data)
            self._run_dab(context, system, fresh=False)
        self.pointer = self.last_pointer = (float(target[0]), float(target[1]))

    def _finish_stroke(self, context, system, event, commit=True):
        if self.stroke is not None:
            changed = bool(self.stroke.placed or self.stroke.removed)
            try:
                self.stroke.end()
            except (ReferenceError, RuntimeError):
                pass
            self.stroke = self.held_mode = self.last_world = self.last_pointer = None
            if changed:
                bpy.ops.ed.undo_push(message="Foliage Brush")  # i18n: undo history entry, named in English
        if self.reapply_dragging:
            changed = self.reapply_changed
            self.reapply_dragging = self.reapply_changed = False
            self.held_mode = self.last_world = self.last_pointer = None
            if changed:
                bpy.ops.ed.undo_push(message="Foliage Reapply")  # i18n: undo history entry, named in English
        if self.single_dragging:
            if commit and self.single_anchor is not None:
                palette = foliage_system.read_palette(system)
                idx = self.single_species_index(palette)
                if idx is not None:
                    sp = palette[idx]
                    layers = scatter_system._layers(system)
                    asset_idx = foliage_stroke.pick_weighted_asset(layers[idx], self.rng) if idx < len(layers) else 0
                    foliage_system.place_single(
                        system, idx, self.single_anchor[0], self.single_anchor[1], scale=self.single_scale,
                        yaw_rad=self.single_yaw, z_offset=sp["z_offset"], align=sp["align"],
                        asset_idx=asset_idx, seed=int(self.rng.integers(0, 2 ** 31)))
                    bpy.ops.ed.undo_push(message="Foliage Single")  # i18n: undo history entry, named in English
            self.single_dragging, self.single_anchor = False, None
        if self.lasso_points:
            if commit:
                mode = "ADD" if event.shift else ("SUBTRACT" if event.ctrl else "REPLACE")
                picked = foliage_brush_draw.project_selection_pick(context, system, self.pointer, self.lasso_points)
                foliage_system.set_selected_indices(system, picked, mode=mode)
            self.lasso_points = []

    def _begin_xform(self, system, mode):
        snap = foliage_system.snapshot_selected(system)
        if snap is None:
            return False
        self.xform_mode, self.xform_snap, self.xform_start_px = mode, snap, self.pointer
        self.xform_last_hit = self.hover_hit[0].copy() if self.hover_hit is not None else None
        pts = foliage_system.selected_world_positions(system)
        self.xform_anchor = pts.mean(axis=0).astype(np.float64) if len(pts) else np.zeros(3)
        self.xform_delta = np.zeros(3, dtype=np.float64)
        self.xform_yaw, self.xform_scale, self.xform_changed = 0.0, 1.0, False
        return True

    def _update_xform(self, context, system):
        if self.xform_start_px is None:
            return
        dx = self.pointer[0] - self.xform_start_px[0]
        if self.xform_mode == "G":
            if self.hover_hit is not None and self.xform_last_hit is not None:
                self.xform_delta += self.hover_hit[0] - self.xform_last_hit
                self.xform_last_hit = self.hover_hit[0].copy()
            else:
                self.xform_delta = foliage_brush_draw.camera_plane_delta(
                    context, self.xform_start_px, self.pointer, self.xform_anchor)
        elif self.xform_mode == "R":
            self.xform_yaw = dx * 0.015
        elif self.xform_mode == "S":
            self.xform_scale = math.exp(dx * 0.005)
        self.xform_changed = True
        foliage_system.apply_snapshot_transform(
            system, self.xform_snap, delta_world=self.xform_delta, total_yaw=self.xform_yaw,
            total_scale=self.xform_scale)

    def _handle_key(self, context, system, event):
        return foliage_brush_draw.handle_brush_key(self, context, system, event)

    def _modal_step(self, context, event):
        system = self.system_now(getattr(context, "view_layer", None))
        if self._context_gone(context, system):
            self._finish_stroke(context, system, event, commit=False)
            self._teardown(context)
            return {"CANCELLED", "PASS_THROUGH"}
        active_drag = self.stroke is not None or self.reapply_dragging or self.single_dragging or bool(self.lasso_points)
        if active_drag and event.type == "WINDOW_DEACTIVATE":
            self._finish_stroke(context, system, event, commit=False)
            context.area.tag_redraw()
            return {"PASS_THROUGH"}
        if active_drag and event.type == "LEFTMOUSE" and event.value == "RELEASE":
            self._finish_stroke(context, system, event, commit=True)
            context.area.tag_redraw()
            return {"RUNNING_MODAL" if input_policy.over_region(event, context.area, context.region) else "PASS_THROUGH"}
        if (self.xform_mode is not None or self.radial_mode is not None) and event.type == "WINDOW_DEACTIVATE":
            self._cancel_xform(system)
            self._cancel_radial(context)
            context.area.tag_redraw()
            return {"PASS_THROUGH"}
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if not input_policy.over_region(event, context.area, context.region):
            if self.stroke is not None or self.reapply_dragging:
                self.last_pointer = self.last_world = None
            elif self.pointer is not None and self.xform_mode is None and self.radial_mode is None:
                self.pointer = self.hover_hit = None
                context.area.tag_redraw()
            return {"PASS_THROUGH"}
        if self.radial_mode is not None:
            return foliage_brush_draw.step_radial_event(self, context, event)
        if self.xform_mode is not None:
            return foliage_brush_draw.step_xform_event(self, context, system, event)
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            if self.single_dragging or self.lasso_points:
                self._finish_stroke(context, system, event, commit=False)
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            self._finish_stroke(context, system, event, commit=True)
            self._teardown(context)
            return {"CANCELLED"}
        if event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS" and not active_drag:
            self._teardown(context)
            return {"CANCELLED"}
        if event.type in {"Z", "Y"} and (event.ctrl or event.oskey) and not active_drag:
            return {"PASS_THROUGH"}
        settings = self.settings(context)
        if settings.tool == "SINGLE" and not active_drag and event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            step = 1.0 if event.type == "WHEELUPMOUSE" else -1.0
            if event.alt:
                self.single_preset_yaw = self.single_yaw = (self.single_preset_yaw or 0.0) + step * math.radians(15.0)
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            if event.shift:
                base = self.single_preset_scale or 1.0
                self.single_preset_scale = self.single_scale = max(0.1, min(20.0, base * (1.1 if step > 0 else 1.0 / 1.1)))
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM"} or (
                event.type.startswith(("NUMPAD_", "NDOF_"))):
            return {"PASS_THROUGH"}
        if event.type == "LEFTMOUSE" and event.alt and not active_drag and getattr(
                getattr(getattr(context, "preferences", None), "inputs", None), "use_mouse_emulate_3_button", False):
            return {"PASS_THROUGH"}
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            self.pointer = (float(event.mouse_region_x), float(event.mouse_region_y))
            excl = foliage_stroke.excluded_for(context.evaluated_depsgraph_get(), system, settings.surface_filter)
            if self.stroke is not None or self.reapply_dragging:
                self._dabs_to_pointer(context, system, excl)
            else:
                self.hover_hit = foliage_stroke.cast_center(context, self.pointer, excl, context.space_data)
                if self.single_dragging and self.single_start_px is not None:
                    self.single_yaw = self.single_base_yaw + (self.pointer[0] - self.single_start_px[0]) * 0.02
                    self.single_scale = max(0.05, min(20.0, self.single_base_scale * math.exp(
                        (self.pointer[1] - self.single_start_px[1]) * 0.005)))
                elif self.lasso_points and math.hypot(
                        self.pointer[0] - self.lasso_points[-1][0], self.pointer[1] - self.lasso_points[-1][1]) >= 6.0:
                    self.lasso_points.append(self.pointer)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS" and not active_drag:
            self.pointer = (float(event.mouse_region_x), float(event.mouse_region_y))
            excl = foliage_stroke.excluded_for(context.evaluated_depsgraph_get(), system, settings.surface_filter)
            self.hover_hit = foliage_stroke.cast_center(context, self.pointer, excl, context.space_data)
            self._begin_stroke(context, system, event)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.value == "PRESS" and not active_drag and self._handle_key(context, system, event):
            context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        try:
            if event.type != "WINDOW_DEACTIVATE" and input_policy.overlay_passes(event, context.window_manager):
                return {"PASS_THROUGH"}
            return self._modal_step(context, event)
        except Exception:
            self._teardown(context)
            raise


CLASSES = (ANGELO_OT_foliage_brush,)
