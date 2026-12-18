# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Editable 3D Motion Trails (knots & Bezier handles), m/s speed badges, debounced live refresh,
3D Speed Ghosts (Edges/Silhouette/Shaded Faces/Points), and 2D Rig Picker."""

import time

try:
    import bpy
except ImportError:
    bpy = None

from . import (
    animator_sliders_core as sl_core,  # noqa: F401
    animator_tools_math as tmath,  # noqa: F401
    animator_trails_draw as tr_draw,
    animator_trails_modal as tr_modal,
    canvas_rtl,
    input_policy,
    viewport_hud,
)
from .animator_pack_spec import RIG_PICKER_PROP, filter_bones_by_mask, project_rig_picker_layout, serialize_picker_layout  # noqa: F401
from .animator_trails_draw import (  # noqa: F401
    BADGE_FRAME_ONLY, BADGE_SPEED_FMT, HUD_FRAME_LABEL, HUD_HANDLE_IN, HUD_HANDLE_LABEL, HUD_HANDLE_OUT,
    HUD_TRAIL_AXIS_SUFFIX, HUD_TRAIL_DELTA_SUFFIX, HUD_TRAIL_HINT, HUD_TRAIL_SPEED_SUFFIX, HUD_TRAIL_TITLE,
    _GPU_CACHE, _draw_points_uniform, _draw_polyline_smooth, _draw_polyline_uniform, _get_cached_batch, _rects_overlap,
)
from .animator_trails_modal import (  # noqa: F401
    _capture_trail_transaction, _restore_trail_transaction, _tag_anim_editors_redraw,
)
from .animator_trails_sampling import (  # noqa: F401
    _inactive_ik_bones, _picker_bone_roles, _select_ghost_edges, _strict_active_slot_fcurves,
    build_rig_picker_data, capture_mesh_ghosts, nudge_motion_trail_bezier_handle, nudge_motion_trail_keyframe,
    read_rig_picker_data, read_rig_picker_mask, resolve_ghost_frame_list, sample_bone_motion_trail, select_picker_bone,
)
from .ui_text import iface_, n_, rpt_

LIVE_TRAIL_DEBOUNCE_SEC = 0.15
DRAG_REFRESH_MIN_DT = 1.0 / 30.0
_LIVE_TIMER = None

_OVERLAY = tr_draw.make_default_overlay()


def _invalidate_gpu_cache():
    tr_draw.invalidate_gpu_cache(_OVERLAY)


def _on_load_pre(*_args):
    clear_ghost_overlay()


_on_load_pre._bpy_persistent = True


def _depsgraph_hits_live_target(scene, depsgraph):
    return tr_modal._depsgraph_hits_live_target(_OVERLAY, scene, depsgraph)


def _is_live_trail_blocked():
    return tr_modal._is_live_trail_blocked(bpy)


def _flush_live_trail(scene=None, *, now=None):
    """Coalesced timer callback that recomputes the live motion trail at most once per debounce window."""
    global _LIVE_TIMER
    if not _OVERLAY["live_enabled"] or _OVERLAY["live_busy"] or not _OVERLAY["live_dirty"]:
        _LIVE_TIMER = None
        return None
    t_now = time.monotonic() if now is None else float(now)
    elapsed = t_now - float(_OVERLAY["live_dirty_at"])
    if elapsed < LIVE_TRAIL_DEBOUNCE_SEC * 0.85:
        return max(0.02, LIVE_TRAIL_DEBOUNCE_SEC - elapsed)
    if _is_live_trail_blocked():
        return LIVE_TRAIL_DEBOUNCE_SEC

    scn = scene
    if scn is None and bpy is not None:
        sname = _OVERLAY["live_scene_name"]
        scn = bpy.data.scenes.get(sname) if sname else None
        if scn is None:
            scn = getattr(bpy.context, "scene", None)
    if scn is None:
        _OVERLAY["live_dirty"] = False
        _LIVE_TIMER = None
        return None

    tgt = scn.objects.get(_OVERLAY["live_target"])
    if tgt is None:
        disable_live_trail_refresh()
        return None

    fs, fe = _OVERLAY["live_range"]
    if (fe - fs) > 120:
        fe = fs + 120
    _OVERLAY["live_dirty"] = False
    _LIVE_TIMER = None
    _OVERLAY["live_busy"] = True
    try:
        res = sample_bone_motion_trail(
            scn,
            tgt,
            bone_name=_OVERLAY["live_bone"],
            frame_start=fs,
            frame_end=fe,
            space=_OVERLAY["live_space"],
            view_layer=scn.view_layers[0] if getattr(scn, "view_layers", None) else None,
        )
        tr_draw.apply_live_trail_sample(_OVERLAY, res, t_now)
        viewport_hud.tag_3d_redraw()
    except Exception:
        pass
    finally:
        _OVERLAY["live_busy"] = False
    return None


def _schedule_live_trail_flush():
    global _LIVE_TIMER
    if bpy is None:
        return
    from . import edit_tool_hold
    if _LIVE_TIMER is None or not bpy.app.timers.is_registered(_LIVE_TIMER):
        _LIVE_TIMER = edit_tool_hold.guarded(_flush_live_trail)
        bpy.app.timers.register(_LIVE_TIMER, first_interval=LIVE_TRAIL_DEBOUNCE_SEC)


def _on_depsgraph_live_trail(scene, depsgraph=None, *, now=None):
    """Flag-only depsgraph marker: never calls ``frame_set`` synchronously; coalesces into a guarded debounce timer."""
    if not _OVERLAY["live_enabled"] or _OVERLAY["live_busy"] or not _OVERLAY["live_target"]:
        return
    if scene is None:
        return
    if not _depsgraph_hits_live_target(scene, depsgraph):
        return
    if scene.objects.get(_OVERLAY["live_target"]) is None:
        disable_live_trail_refresh()
        return
    _OVERLAY["live_dirty"] = True
    _OVERLAY["live_dirty_at"] = time.monotonic() if now is None else float(now)
    _OVERLAY["live_scene_name"] = getattr(scene, "name", "")
    _schedule_live_trail_flush()


_on_depsgraph_live_trail._bpy_persistent = True


def enable_live_trail_refresh(target_name, bone_name="", frame_start=1, frame_end=24, space="WORLD"):
    """Enable debounced, bounded live motion-trail updates when posing or editing keys."""
    fs, fe = int(min(frame_start, frame_end)), int(max(frame_start, frame_end))
    fe = min(fe, fs + 120)
    _OVERLAY.update(
        live_target=str(target_name or ""),
        live_bone=str(bone_name or ""),
        live_range=(fs, fe),
        live_space=str(space or "WORLD").upper(),
        live_enabled=True,
        live_dirty=False,
        live_dirty_at=0.0,
    )
    if bpy is not None:
        from . import app_hooks
        app_hooks.add_handler(bpy.app.handlers.depsgraph_update_post, _on_depsgraph_live_trail)


def disable_live_trail_refresh():
    global _LIVE_TIMER
    _OVERLAY.update(
        live_enabled=False, live_target="", live_bone="", live_busy=False,
        live_dirty=False, live_dirty_at=0.0, live_scene_name="",
    )
    if _LIVE_TIMER is not None and bpy is not None:
        try:
            if bpy.app.timers.is_registered(_LIVE_TIMER):
                bpy.app.timers.unregister(_LIVE_TIMER)
        except Exception:
            pass
    _LIVE_TIMER = None
    if bpy is not None:
        from . import app_hooks
        app_hooks.remove_handler(bpy.app.handlers.depsgraph_update_post, _on_depsgraph_live_trail)


def live_trail_enabled():
    return bool(_OVERLAY["live_enabled"])


def speed_labels_enabled():
    return bool(_OVERLAY["show_speed_labels"])


def set_speed_labels_enabled(enabled):
    _OVERLAY["show_speed_labels"] = bool(enabled)
    viewport_hud.tag_3d_redraw()


def _draw_overlay_3d():
    tr_draw.draw_overlay_3d(_OVERLAY)


def _draw_overlay_2d():
    tr_draw.draw_overlay_2d(_OVERLAY)


def overlay_active():
    return _OVERLAY["handler"] is not None


def clear_ghost_overlay():
    """Remove 3D ghosting & motion-trail GPU overlays (3D + 2D labels) and live refresh hooks cleanly."""
    disable_live_trail_refresh()
    if bpy is not None:
        for key in ("handler", "handler_2d"):
            if _OVERLAY[key] is not None:
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(_OVERLAY[key], "WINDOW")
                except Exception:
                    pass
    tr_draw.reset_overlay_state(_OVERLAY)
    viewport_hud.tag_3d_redraw()


def install_ghost_overlay(
    past_lines=None, future_lines=None, trail_lines=None, trail_knots=None, trail_colors=None,
    trail_beads=None, trail_space=None, *,
    ghost_colored_lines=None, ghost_line_colors=None, ghost_tris=None, ghost_tri_colors=None,
    ghost_points=None, ghost_point_colors=None, trail_handle_lines=None, trail_handle_points=None,
    speed_labels=None, trail_labels=None, ghost_labels=None, show_speed_labels=None,
    trail_cfg=None, ghost_cfg=None,
):
    """Install or update the 3D POST_VIEW + 2D POST_PIXEL overlays, preserving any channel passed as ``None``."""
    if bpy is None:
        return False
    tr_draw.update_overlay_data(
        _OVERLAY,
        past_lines=past_lines, future_lines=future_lines, trail_lines=trail_lines, trail_knots=trail_knots,
        trail_colors=trail_colors, trail_beads=trail_beads, trail_space=trail_space,
        ghost_colored_lines=ghost_colored_lines, ghost_line_colors=ghost_line_colors,
        ghost_tris=ghost_tris, ghost_tri_colors=ghost_tri_colors,
        ghost_points=ghost_points, ghost_point_colors=ghost_point_colors,
        trail_handle_lines=trail_handle_lines, trail_handle_points=trail_handle_points,
        speed_labels=speed_labels, trail_labels=trail_labels, ghost_labels=ghost_labels,
        show_speed_labels=show_speed_labels, trail_cfg=trail_cfg, ghost_cfg=ghost_cfg,
    )
    if _OVERLAY["handler"] is None:
        _OVERLAY["handler"] = bpy.types.SpaceView3D.draw_handler_add(_draw_overlay_3d, (), "WINDOW", "POST_VIEW")
    if _OVERLAY["handler_2d"] is None:
        _OVERLAY["handler_2d"] = bpy.types.SpaceView3D.draw_handler_add(_draw_overlay_2d, (), "WINDOW", "POST_PIXEL")
    viewport_hud.tag_3d_redraw()
    return True


def _refresh_cached_ghosts(scene, view_layer=None):
    tr_modal.refresh_cached_ghosts(_OVERLAY, install_ghost_overlay, scene, view_layer=view_layer)


def refresh_active_overlays(scene, view_layer=None):
    tr_modal.refresh_active_overlays(
        _OVERLAY, overlay_active, sample_bone_motion_trail, install_ghost_overlay, scene, view_layer=view_layer,
    )


def _draw_trail_edit_hud(op, context=None):
    region = getattr(context, "region", None) if context is not None else None
    if region is None and bpy is not None:
        region = getattr(bpy.context, "region", None)
    if region is None:
        return
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            tr_draw.draw_trail_edit_hud_body(op, region)
    finally:
        canvas_rtl.end()


if bpy is not None:
    class ANGELO_OT_anim_motion_trail_edit(bpy.types.Operator):
        bl_idname = "angelo.anim_motion_trail_edit"
        bl_label = "Edit 3D Motion Trail & Handles"
        bl_description = "Interactively pick and drag 3D motion trail keyframe knots and Bezier tangent handles in the viewport"
        bl_options = {"REGISTER", "UNDO"}

        target_name: bpy.props.StringProperty(name="Target", default="", options={"SKIP_SAVE"})
        bone_name: bpy.props.StringProperty(name="Bone", default="", options={"SKIP_SAVE"})
        frame_start: bpy.props.IntProperty(name="Start Frame", default=1)
        frame_end: bpy.props.IntProperty(name="End Frame", default=60)
        space: bpy.props.EnumProperty(
            name="Arc Space",
            items=(
                ("WORLD", n_("World"), n_("Edit trail in world space")),
                ("CAMERA", n_("Camera"), n_("Display trail in camera space while editing world keyframes")),
            ),
            default="WORLD",
        )

        _draw_2d = _target = _cur_knots = _cur_handles = _cur_handle_disp = _cur_speeds = None
        _cam_disp_to_world = _session_tx = _drag_tx = _active_frame = _drag_start_world = None
        _bone_name = _axis_lock = ""
        _space = "WORLD"
        _fs, _fe = 1, 60
        _knot_frames = ()
        _active_kind, _active_side = "KNOT", "RIGHT"
        _dragging = _committed = _dirty = _armed = False
        _drag_dist_m = _last_drag_refresh = 0.0

        def _cleanup_hud(self, context):
            _OVERLAY["active_pick_point"] = None
            _OVERLAY["hover_pick_point"] = None
            if self._draw_2d is not None:
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(self._draw_2d, "WINDOW")
                except Exception:
                    pass
                self._draw_2d = None
            viewport_hud.clear_status(context)
            _tag_anim_editors_redraw(context)

        def _restore_session(self, context):
            if self._committed or self._target is None or not self._session_tx:
                return
            _restore_trail_transaction(context.scene, self._target, self._session_tx, context.view_layer)
            try:
                self._refresh_trail(context)
                _refresh_cached_ghosts(context.scene, context.view_layer)
            except Exception:
                pass

        def _restore_current_drag(self, context):
            if self._target is None or not self._drag_tx:
                return
            _restore_trail_transaction(context.scene, self._target, self._drag_tx, context.view_layer)
            self._drag_tx = None
            self._dragging = False
            self._drag_dist_m = 0.0
            try:
                self._refresh_trail(context)
                _refresh_cached_ghosts(context.scene, context.view_layer)
            except Exception:
                pass

        def _refresh_trail(self, context, *, install=True):
            return tr_modal.refresh_modal_trail(
                self, _OVERLAY, sample_bone_motion_trail, install_ghost_overlay, context, install=install,
            )

        def invoke(self, context, _event):
            from . import agent_tool_scope
            if agent_tool_scope.agent_acting():
                return {"CANCELLED"}
            if context.area is None or context.area.type != "VIEW_3D":
                self.report({"ERROR"}, rpt_("Run Edit 3D Motion Trail Knots from a 3D Viewport"))
                return {"CANCELLED"}
            tgt = context.scene.objects.get(self.target_name) if self.target_name else context.active_object
            if tgt is None:
                self.report({"ERROR"}, rpt_("Select an animated armature or object first"))
                return {"CANCELLED"}
            for blk in (tgt, getattr(tgt, "data", None)):
                if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
                    self.report({"ERROR"}, rpt_("Cannot edit motion trail on a linked or overridden object"))
                    return {"CANCELLED"}
            bname = self.bone_name.strip()
            if tgt.type == "ARMATURE" and not bname and tgt.data.bones.active is not None:
                bname = tgt.data.bones.active.name
            fs, fe = min(int(self.frame_start), int(self.frame_end)), max(int(self.frame_start), int(self.frame_end))
            space_u = str(self.space or "WORLD").upper()
            if space_u == "CAMERA" and getattr(context.scene, "camera", None) is None:
                self.report({"ERROR"}, rpt_("Camera-space motion arc requires an active scene camera"))
                return {"CANCELLED"}
            self._target, self._bone_name, self._fs, self._fe, self._space = tgt, bname, fs, fe, space_u
            try:
                res = self._refresh_trail(context, install=False)
            except ValueError as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            if not res["knot_frames"]:
                self.report({"ERROR"}, rpt_("No keyframes found in frame range for motion trail editing"))
                return {"CANCELLED"}
            self._session_tx = _capture_trail_transaction(context.scene, tgt, bname)
            self._drag_tx = None
            self._knot_frames = tuple(res["knot_frames"])
            self._active_frame = self._knot_frames[0]
            self._active_kind, self._active_side, self._axis_lock = "KNOT", "RIGHT", ""
            self._dragging = self._committed = self._dirty = self._armed = False
            self._drag_dist_m = self._last_drag_refresh = 0.0
            self._refresh_trail(context, install=True)
            self._draw_2d = bpy.types.SpaceView3D.draw_handler_add(_draw_trail_edit_hud, (self, context), "WINDOW", "POST_PIXEL")
            viewport_hud.set_status(context, iface_(HUD_TRAIL_HINT))
            context.window_manager.modal_handler_add(self)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        def _pick_element(self, context, mouse_xy, *, prefer_handle=False):
            return tr_modal.pick_trail_element(self, context, mouse_xy, prefer_handle=prefer_handle)

        def _display_delta_to_world(self, frame, delta_disp):
            return tr_modal.display_delta_to_world(self, frame, delta_disp)

        def _apply_axis_constraint(self, delta):
            return tr_modal.apply_axis_constraint(self, delta)

        def modal(self, context, event):
            if input_policy.overlay_passes(event, context.window_manager) or event.type in viewport_hud.NAV_EVENTS:
                return {"PASS_THROUGH"}
            if event.type == "ESC" and event.value == "PRESS":
                self._restore_session(context)
                self._cleanup_hud(context)
                return {"CANCELLED"}
            if event.type == "RIGHTMOUSE" and event.value == "PRESS":
                if self._dragging:
                    self._restore_current_drag(context)
                    _tag_anim_editors_redraw(context)
                    return {"RUNNING_MODAL"}
                self._restore_session(context)
                self._cleanup_hud(context)
                return {"CANCELLED"}
            if event.type in {"LEFTMOUSE", "MOUSEMOVE"}:
                self._armed = True
            if event.type in {"X", "Y", "Z"} and event.value == "PRESS":
                self._axis_lock = "" if self._axis_lock == event.type else event.type
                _tag_anim_editors_redraw(context)
                return {"RUNNING_MODAL"}
            if event.type == "L" and event.value == "PRESS":
                set_speed_labels_enabled(not speed_labels_enabled())
                return {"RUNNING_MODAL"}
            if event.type in {"RET", "NUMPAD_ENTER", "SPACE"} and event.value == "PRESS":
                if not getattr(self, "_armed", False):
                    return {"RUNNING_MODAL"}
                self._committed = True
                if self._dirty:
                    _refresh_cached_ghosts(context.scene, context.view_layer)
                self._cleanup_hud(context)
                return {"FINISHED"} if self._dirty else {"CANCELLED"}
            if event.type == "LEFTMOUSE":
                tr_modal.handle_modal_leftmouse(self, _OVERLAY, context, event, _refresh_cached_ghosts)
            elif event.type == "MOUSEMOVE" and context.region_data is not None:
                throttled, warn_msg = tr_modal.handle_modal_mousemove(
                    self, _OVERLAY, context, event, min_dt=DRAG_REFRESH_MIN_DT,
                )
                if throttled:
                    return {"RUNNING_MODAL"}
                if warn_msg:
                    self.report({"WARNING"}, warn_msg)
            _tag_anim_editors_redraw(context)
            return {"RUNNING_MODAL"}

        def cancel(self, context):
            self._restore_session(context)
            self._cleanup_hud(context)

    CLASSES = (ANGELO_OT_anim_motion_trail_edit,)
else:
    CLASSES = ()


def register():
    if bpy is not None:
        from . import app_hooks
        app_hooks.add_handler(bpy.app.handlers.load_pre, _on_load_pre)
        for cls in CLASSES:
            bpy.utils.register_class(cls)


def unregister():
    clear_ghost_overlay()
    if bpy is not None:
        for cls in reversed(CLASSES):
            bpy.utils.unregister_class(cls)
        from . import app_hooks
        app_hooks.remove_handler(bpy.app.handlers.load_pre, _on_load_pre)
