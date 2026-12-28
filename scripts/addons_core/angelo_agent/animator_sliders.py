# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Animation Sliders docked Timeline/Graph toolbar, Popover & interactive modal scrubber.

Works seamlessly across Armature Pose Bones, Object Transforms, and Mesh Shape Keys while strictly
scoping edits to each datablock's own active Blender 5.3 Action Layer and Action Slot.
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import (
    agent_tool_scope,
    animator_sliders_math as smath,
    canvas_rtl,
    input_policy,
    viewport_hud,
)
from .animator_sliders_core import (
    _BONE_DP_RE,
    _KEY_DP_RE,
    _KeySnap,
    _active_slot_fcurves,
    _apply_key_snap,
    _apply_simplify_bake_to_fcurve,
    _apply_tangent_ease,
    _capture_key_snap,
    _collect_target_entries,
    _determine_batch_selection_scope,
    _post_normalize_quaternions,
    _resolve_selected_key_indices,
    _restore_fcurves,
    _snapshot_fcurves,
    apply_anim_slider,
)
from .ui_text import iface_, n_, plural_, rpt_

_BAR_STATE = {
    "expanded": False,
    "mode": "TWEEN",
    "overshoot": True,
    "include_shape_keys": True,
    "seed": 0,
    "max_time_shift": 12.0,
}

SLIDER_ITEMS = (
    ("TWEEN", n_("Tween"), n_("Blend between previous and next keyframe (0 = midpoint, supports overshoot)")),
    ("BLEND_NEIGHBOR", n_("Blend to Neighbor"), n_("Pull keys toward the left (< 0) or right (> 0) neighboring keyframe")),
    ("BLEND_DEFAULT", n_("Blend to Default"), n_("Blend keys toward rest/default pose or neutral shape key value")),
    ("BLEND_EASE", n_("Blend to Ease"), n_("Shape motion between neighbors toward ease-in (< 0) or ease-out (> 0)")),
    ("PUSH_PULL", n_("Push / Pull"), n_("Exaggerate (> 0) or relax (< 0) poses relative to surrounding keyframes")),
    ("SCALE_LEFT", n_("Scale Left"), n_("Scale curve values anchored to the left neighbor keyframe")),
    ("SCALE_RIGHT", n_("Scale Right"), n_("Scale curve values anchored to the right neighbor keyframe")),
    ("SCALE_AVERAGE", n_("Scale Average"), n_("Amplify or dampen curve amplitude around the selection mean")),
    ("SCALE_DEFAULT", n_("Scale Default"), n_("Amplify or dampen values relative to rest/default")),
    ("CONNECT_NEIGHBOR", n_("Connect to Neighbor"), n_("Shift the selected curve segment to meet its left or right neighbor")),
    ("BLEND_INFINITY", n_("Blend to Infinity"), n_("Blend toward the extrapolated incoming or outgoing trajectory slope")),
    ("SMOOTH_HARSH", n_("Smooth | Harsh"), n_("Smooth noisy curves (< 0) or sharpen peaks and accents (> 0)")),
    ("SIMPLIFY_BAKE", n_("Simplify | Bake"), n_("Decimate redundant keys (< 0) or bake dense frames (> 0)")),
    ("TIME_OFFSET", n_("Time Offset"), n_("Slide curve phase smoothly forward or backward in time")),
    ("TIME_OFFSET_STAGGER", n_("Time Offset Stagger"), n_("Progressive parent-to-child chain stagger for overlapping action")),
    ("WAVE_NOISE", n_("Wave | Noise"), n_("Add smooth sinusoidal wave (< 0) or seeded organic noise (> 0)")),
    ("EASE_TANGENTS", n_("Ease Tangents"), n_("Tighten or relax Bezier handle tension without moving key values")),
)

_QUICK_BAR_MODES = (
    "TWEEN",
    "BLEND_NEIGHBOR",
    "BLEND_EASE",
    "PUSH_PULL",
    "SMOOTH_HARSH",
    "TIME_OFFSET_STAGGER",
    "SCALE_LEFT",
    "SCALE_RIGHT",
    "WAVE_NOISE",
)

_MSG_NO_TARGET = n_("Select an animated armature, object, or mesh with shape keys.")
_MSG_NO_CURVES = n_("No editable keyframes found for the active selection.")
_MSG_APPLIED = n_("Applied {mode} ({factor:+.0%}) across {curves} curve ({keys} key updated).")
_MSG_APPLIED_PLURAL = n_("Applied {mode} ({factor:+.0%}) across {curves} curves ({keys} keys updated).")
_HUD_TITLE = n_("Anim Slider — {mode} | Factor: {factor:+.0%}")
_HUD_TITLE_OV = n_("Anim Slider — {mode} | Factor: {factor:+.0%} (Overshoot)")
_HUD_HINT = n_("Drag L/R: Scrub | Shift: Fine | O: Overshoot | Wheel/Tab: Mode | LMB/Enter: Apply | RMB/Esc: Cancel")
_HEADER_SCRUB = n_("{mode}: {factor:+.0%} | Shift: Fine | O: Overshoot | Tab: Mode | Esc: Cancel")
_HEADER_SCRUB_OV = n_("{mode}: {factor:+.0%} [Overshoot] | Shift: Fine | O: Overshoot | Tab: Mode | Esc: Cancel")
_LBL_SLIDERS = n_("Sliders")
_LBL_QUICK_FACTORS = n_("Quick Steps")
_LBL_OPTIONS = n_("Options")
_LBL_OVERSHOOT = n_("Allow Overshoot")
_LBL_SHAPE_KEYS = n_("Include Shape Keys")
_LBL_ACTIVE_MODE = n_("Active Slider")
_LBL_SCRUB_BTN = n_("Interactive Scrub")


def _mode_label(mode_id, translate=iface_):
    for mid, lbl, _desc in SLIDER_ITEMS:
        if mid == mode_id:
            return translate(lbl)
    return str(mode_id)


def _resolve_active_target(context):
    obj = getattr(context, "active_object", None)
    if obj is not None:
        return obj
    sel = list(getattr(context, "selected_objects", ()) or ())
    return sel[0] if sel else None


def _context_ui_scale(context):
    prefs = getattr(context, "preferences", None)
    sys_prefs = getattr(prefs, "system", None)
    raw = getattr(sys_prefs, "ui_scale", 1.0)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return 1.0
    return val if val >= 0.5 else 1.0


def _scrub_factor_from_mouse(mouse_x, start_x, *, shift=False, overshoot=True, ui_scale=1.0):
    scale = (900.0 if shift else 260.0) * max(0.5, float(ui_scale))
    lim = 2.0 if overshoot else 1.0
    raw = (float(mouse_x) - float(start_x)) / scale
    return max(-lim, min(lim, raw))


class ANGELO_OT_anim_sliders_toggle(bpy.types.Operator):
    """Expand or collapse the compact Angelo Animation Sliders bar in the Timeline and Graph Editor"""

    bl_idname = "angelo.anim_sliders_toggle"
    bl_label = "Toggle Animation Sliders Bar"
    bl_description = "Show or hide inline Animation Slider quick-scrub buttons in the Timeline, Dope Sheet, and Graph Editor"
    bl_options = {"REGISTER"}

    def execute(self, context):
        _BAR_STATE["expanded"] = not _BAR_STATE["expanded"]
        if getattr(context, "area", None) is not None:
            context.area.tag_redraw()
        return {"FINISHED"}


class ANGELO_OT_anim_slider_apply(bpy.types.Operator):
    """Apply an Animbot/Animo-grade animation slider step to selected pose bones, objects, or shape keys"""

    bl_idname = "angelo.anim_slider_apply"
    bl_label = "Apply Animation Slider"
    bl_description = "Apply an animation curve slider (Tween, Blend, Ease, Push/Pull, Smooth, Stagger, Wave/Noise, etc.)"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Slider Mode",
        items=[(k, v, d) for k, v, d in SLIDER_ITEMS],
        default="TWEEN",
    )
    factor: FloatProperty(name="Factor", default=0.5, min=-2.0, max=2.0, soft_min=-1.0, soft_max=1.0)
    overshoot: BoolProperty(name="Overshoot", default=True)
    include_shape_keys: BoolProperty(name="Include Shape Keys", default=True)
    use_frame_range: BoolProperty(name="Use Frame Range", default=False)
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    max_time_shift: FloatProperty(name="Max Time Shift", default=12.0, min=0.5, max=120.0)
    seed: IntProperty(name="Seed", default=0, min=0, max=10000)

    def execute(self, context):
        target = _resolve_active_target(context)
        if target is None:
            self.report({"ERROR"}, rpt_(_MSG_NO_TARGET))
            return {"CANCELLED"}
        _BAR_STATE["mode"] = self.mode
        fs = self.frame_start if self.use_frame_range else None
        fe = self.frame_end if self.use_frame_range else None
        try:
            res = apply_anim_slider(
                context.scene,
                target,
                mode=self.mode,
                factor=self.factor,
                frame_start=fs,
                frame_end=fe,
                include_shape_keys=self.include_shape_keys,
                overshoot=self.overshoot,
                max_time_shift=self.max_time_shift,
                seed=self.seed,
                view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if res["curves_modified"] <= 0:
            self.report({"WARNING"}, rpt_(_MSG_NO_CURVES))
            return {"CANCELLED"}
        curves = int(res["curves_modified"])
        keys = int(res["keys_modified"])
        msg = _MSG_APPLIED if curves == 1 and keys == 1 else _MSG_APPLIED_PLURAL
        self.report({"INFO"}, rpt_(msg).format(
            mode=_mode_label(self.mode, rpt_),
            factor=self.factor,
            curves=curves,
            keys=keys,
        ))
        return {"FINISHED"}


class ANGELO_OT_anim_slider_scrub(bpy.types.Operator):
    """Interactively scrub any of the 17 Angelo Animation Sliders with live preview and Escape rollback"""

    bl_idname = "angelo.anim_slider_scrub"
    bl_label = "Scrub Animation Slider"
    bl_description = "Drag left or right to interactively scrub an animation slider (Shift: fine, O: overshoot, Tab: cycle mode)"
    bl_options = {"REGISTER", "UNDO", "BLOCKING"}

    mode: EnumProperty(
        name="Slider Mode",
        items=[(k, v, d) for k, v, d in SLIDER_ITEMS],
        default="TWEEN",
    )
    overshoot: BoolProperty(name="Overshoot", default=True)
    include_shape_keys: BoolProperty(name="Include Shape Keys", default=True)
    target_name: StringProperty(name="Target Object", default="")

    _target = None
    _entries = None
    _snapshots = None
    _start_x = 0
    _factor = 0.0
    _last_changed_curves = 0
    _last_changed_keys = 0
    _hud_handle = None
    _space_type = "VIEW_3D"

    def _draw_hud(self):
        if self._space_type != "VIEW_3D":
            return
        region = getattr(bpy.context, "region", None)
        if region is None:
            return
        tpl = _HUD_TITLE_OV if self.overshoot else _HUD_TITLE
        title = iface_(tpl).format(mode=_mode_label(self.mode), factor=self._factor)
        canvas_rtl.begin(region.width)
        try:
            with canvas_rtl.unmirrored():
                viewport_hud.draw_hud_pill(region, canvas_rtl.visual(title), canvas_rtl.visual(iface_(_HUD_HINT)))
        finally:
            canvas_rtl.end()

    def _cleanup(self, context):
        if self._hud_handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._hud_handle, "WINDOW")
            except Exception:
                pass
            self._hud_handle = None
        if getattr(context, "area", None) is not None:
            context.area.header_text_set(None)
            context.area.tag_redraw()
        viewport_hud.clear_status(context)
        viewport_hud.tag_3d_redraw(context)

    def _preview(self, context):
        _restore_fcurves(self._snapshots)
        res = apply_anim_slider(
            context.scene,
            self._target,
            mode=self.mode,
            factor=self._factor,
            include_shape_keys=self.include_shape_keys,
            overshoot=self.overshoot,
            view_layer=context.view_layer,
        )
        self._last_changed_curves = int(res.get("curves_modified", 0))
        self._last_changed_keys = int(res.get("keys_modified", 0))
        if getattr(context, "area", None) is not None:
            tpl = _HEADER_SCRUB_OV if self.overshoot else _HEADER_SCRUB
            context.area.header_text_set(
                iface_(tpl).format(mode=_mode_label(self.mode), factor=self._factor)
            )
            context.area.tag_redraw()
        viewport_hud.tag_3d_redraw()

    def invoke(self, context, event):
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        target = bpy.data.objects.get(self.target_name) if self.target_name else _resolve_active_target(context)
        if target is None:
            self.report({"ERROR"}, rpt_(_MSG_NO_TARGET))
            return {"CANCELLED"}
        entries = _collect_target_entries(
            context.scene, target, include_shape_keys=self.include_shape_keys,
        )
        if not entries:
            self.report({"WARNING"}, rpt_(_MSG_NO_CURVES))
            return {"CANCELLED"}
        try:
            self._target = target
            self._entries = entries
            self._snapshots = _snapshot_fcurves(entries)
            self._start_x = int(event.mouse_x)
            self._factor = 0.0
            self._last_changed_curves = 0
            self._last_changed_keys = 0
            _BAR_STATE["mode"] = self.mode
            area = getattr(context, "area", None)
            self._space_type = area.type if area is not None else "VIEW_3D"
            if self._space_type == "VIEW_3D":
                self._hud_handle = bpy.types.SpaceView3D.draw_handler_add(self._draw_hud, (), "WINDOW", "POST_PIXEL")
            viewport_hud.set_status(context, iface_(_HUD_HINT))
            self._preview(context)
            context.window_manager.modal_handler_add(self)
        except Exception as exc:
            if self._snapshots:
                try:
                    _restore_fcurves(self._snapshots)
                except Exception:
                    pass
            self._cleanup(context)
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        if self._snapshots:
            _restore_fcurves(self._snapshots)
            if getattr(context, "view_layer", None) is not None:
                context.view_layer.update()
        self._cleanup(context)

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if event.type == "MOUSEMOVE":
            self._factor = _scrub_factor_from_mouse(
                event.mouse_x,
                self._start_x,
                shift=bool(event.shift),
                overshoot=bool(self.overshoot),
                ui_scale=_context_ui_scale(context),
            )
            self._preview(context)
            return {"RUNNING_MODAL"}
        if event.type == "O" and event.value == "PRESS":
            self.overshoot = not self.overshoot
            _BAR_STATE["overshoot"] = self.overshoot
            self._preview(context)
            return {"RUNNING_MODAL"}
        if event.type in ("TAB", "WHEELUPMOUSE", "WHEELDOWNMOUSE") and (event.value == "PRESS" or event.type.startswith("WHEEL")):
            modes = list(smath.SLIDER_MODES)
            step = -1 if (event.type == "WHEELDOWNMOUSE" or event.shift) else 1
            self.mode = modes[(modes.index(self.mode) + step) % len(modes)]
            _BAR_STATE["mode"] = self.mode
            self._preview(context)
            return {"RUNNING_MODAL"}
        if event.type in ("LEFTMOUSE", "RET", "NUMPAD_ENTER", "SPACE") and event.value == "PRESS":
            self._cleanup(context)
            curves = int(self._last_changed_curves)
            keys = int(self._last_changed_keys)
            msg = _MSG_APPLIED if curves == 1 and keys == 1 else _MSG_APPLIED_PLURAL
            self.report({"INFO"}, rpt_(msg).format(
                mode=_mode_label(self.mode, rpt_),
                factor=self._factor,
                curves=curves,
                keys=keys,
            ))
            return {"FINISHED"}
        if event.type in ("RIGHTMOUSE", "ESC") and event.value == "PRESS":
            _restore_fcurves(self._snapshots)
            if getattr(context, "view_layer", None) is not None:
                context.view_layer.update()
            self._cleanup(context)
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}


class ANGELO_PT_anim_sliders_popover(bpy.types.Panel):
    """Full 17-slider Angelo Animation Sliders popover docked in Graph Editor, Dope Sheet, and Timeline"""

    bl_idname = "ANGELO_PT_anim_sliders_popover"
    bl_label = "Animation Sliders"
    bl_description = ""
    bl_space_type = "GRAPH_EDITOR"
    bl_region_type = "HEADER"
    bl_ui_units_x = 15

    def draw(self, context):
        layout = self.layout
        cur_mode = _BAR_STATE["mode"]
        row = layout.row(align=True)
        row.label(text=f"{iface_(_LBL_ACTIVE_MODE)}: {_mode_label(cur_mode)}", translate=False)
        op_s = row.operator("angelo.anim_slider_scrub", text=iface_(_LBL_SCRUB_BTN), icon="ARROW_LEFTRIGHT", translate=False)
        op_s.mode = cur_mode
        op_s.overshoot = _BAR_STATE["overshoot"]
        op_s.include_shape_keys = _BAR_STATE["include_shape_keys"]

        box = layout.box()
        box.label(text=iface_(_LBL_QUICK_FACTORS), translate=False)
        qrow = box.row(align=True)
        for val, lbl in ((-1.0, "-100%"), (-0.5, "-50%"), (-0.25, "-25%"), (0.25, "+25%"), (0.5, "+50%"), (1.0, "+100%")):
            op = qrow.operator("angelo.anim_slider_apply", text=lbl, translate=False)
            op.mode = cur_mode
            op.factor = val
            op.overshoot = _BAR_STATE["overshoot"]
            op.include_shape_keys = _BAR_STATE["include_shape_keys"]

        grid = layout.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        for mid, lbl, _desc in SLIDER_ITEMS:
            badge = smath.SLIDER_BADGES.get(mid, mid[:2])
            op = grid.operator(
                "angelo.anim_slider_scrub",
                text=f"[{badge}] {iface_(lbl)}",
                depress=(mid == cur_mode),
                translate=False,
            )
            op.mode = mid
            op.overshoot = _BAR_STATE["overshoot"]
            op.include_shape_keys = _BAR_STATE["include_shape_keys"]


def _draw_sliders_header(self, _context):
    layout = self.layout
    layout.separator(factor=0.4)
    row = layout.row(align=True)
    row.operator(
        "angelo.anim_sliders_toggle",
        text=iface_(_LBL_SLIDERS),
        icon="IPO_EASE_IN_OUT",
        depress=_BAR_STATE["expanded"],
        translate=False,
    )
    if _BAR_STATE["expanded"]:
        for mid in _QUICK_BAR_MODES:
            op = row.operator(
                "angelo.anim_slider_scrub",
                text=smath.SLIDER_BADGES[mid],
                depress=(mid == _BAR_STATE["mode"]),
                translate=False,
            )
            op.mode = mid
            op.overshoot = _BAR_STATE["overshoot"]
            op.include_shape_keys = _BAR_STATE["include_shape_keys"]
    row.popover("ANGELO_PT_anim_sliders_popover", text="")


_HEADER_TARGETS = ("GRAPH_HT_header", "DOPESHEET_HT_header", "TIME_HT_editor_buttons")

CLASSES = (
    ANGELO_OT_anim_sliders_toggle,
    ANGELO_OT_anim_slider_apply,
    ANGELO_OT_anim_slider_scrub,
    ANGELO_PT_anim_sliders_popover,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    for hname in _HEADER_TARGETS:
        hdr = getattr(bpy.types, hname, None)
        if hdr is not None:
            hdr.append(_draw_sliders_header)


def unregister():
    for hname in _HEADER_TARGETS:
        hdr = getattr(bpy.types, hname, None)
        if hdr is not None:
            try:
                hdr.remove(_draw_sliders_header)
            except Exception:
                pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
