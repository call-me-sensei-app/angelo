# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-modal passive 2D GPU viewport overlay & file-picker operators for Motion Video Reference Deck."""

from dataclasses import dataclass, field
import math
from pathlib import Path
import time

import bpy
from bpy.props import StringProperty

from ...input_policy import modal_options
from . import deck_doc as dd, frame_cache as fcache, overlay_draw as ov_draw, overlay_input as ov_in, timing

IDENTITY = "angelo.motion_ref_deck_overlay"


@dataclass
class DeckRuntimeState:
    active: bool = False
    playing: bool = True
    started_at: float = field(default_factory=time.monotonic)
    paused_elapsed: float = 0.0
    step_delta: int = 0
    selected_cell: int = 0
    draw_enabled: bool = False
    draw_tool: str = "FREEHAND"
    drag_mode: str = ""
    drag_start_xy: tuple = (0.0, 0.0)
    drag_orig_rect: list = field(default_factory=lambda: [0.58, 0.08, 0.40, 0.56])
    drag_preview_rect: list = None
    pan_cell_idx: int = 0
    pan_orig_xy: list = field(default_factory=lambda: [0.0, 0.0])
    pan_preview_xy: list = None
    plumb_preview_x: float = None
    scrub_target_frames: dict = field(default_factory=dict)
    scrub_scene_frames: dict = field(default_factory=dict)
    scrub_orig_entry: tuple = None
    draw_cell_idx: int = 0
    draw_frame: int = 0
    live_stroke_pts: list = field(default_factory=list)
    last_clip_frames: dict = field(default_factory=dict)
    last_clip_dims: dict = field(default_factory=dict)
    play_origin_frames: dict = field(default_factory=dict)
    play_origin_times: dict = field(default_factory=dict)
    text_edit_active: bool = False
    text_edit_buf: str = ""
    text_edit_annot_id: str = ""
    text_edit_cell_idx: int = 0
    text_edit_frame: int = 0
    text_edit_uv: list = None
    hover_footer_idx: int = -1
    draw_handle: object = None
    timer_running: bool = False
    modal_running: bool = False
    modal_gen: int = 0
    cached_raw_key: tuple = (0, None)
    cached_doc: dict = None
    area_ptr: int = 0


_STATE = DeckRuntimeState()


def is_open():
    return bool(_STATE.active)


def is_playing():
    return bool(_STATE.playing)


def set_playing(flag):
    """Toggle independent playback preserving scrubbed/paused clip origins without snapping back."""
    nxt = bool(flag)
    if nxt == _STATE.playing:
        return
    now = time.monotonic()
    if nxt:
        _STATE.started_at = now - max(0.0, float(_STATE.paused_elapsed))
        # Rebase any scrubbed clip so independent playback resumes smoothly from its scrubbed frame.
        for cid, target_f in list(_STATE.scrub_target_frames.items()):
            _STATE.play_origin_frames[cid] = int(target_f)
            _STATE.play_origin_times[cid] = now
        _STATE.scrub_target_frames.clear()
        _STATE.scrub_scene_frames.clear()
        _STATE.step_delta = 0
    else:
        _STATE.paused_elapsed = max(0.0, now - float(_STATE.started_at))
        for cid, cur_f in list(_STATE.last_clip_frames.items()):
            _STATE.play_origin_frames[cid] = int(cur_f)
            _STATE.play_origin_times[cid] = now
    _STATE.playing = nxt


def visible_clip_frame(clip, scene):
    """Public frame resolver shared with ``ops.py`` so agent/UI annotations match visible scrubbed frames."""
    return _resolve_clip_frame(clip, scene)


def selected_clip_id(doc):
    """Return the selected clip ID on the active board, or '' when an empty grid cell is selected."""
    board = dd.get_board(doc)
    clips = dd.filter_clips_by_tag(board)
    idx = int(_STATE.selected_cell)
    if 0 <= idx < len(clips):
        return str(clips[idx].get("id") or "")
    return ""


def _blend_dir():
    fp = getattr(bpy.data, "filepath", "") or ""
    return str(Path(fp).resolve().parent) if fp else ""


def _tag_view3d_redraw():
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for win in wm.windows:
        scr = getattr(win, "screen", None)
        if scr is None:
            continue
        for area in scr.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _tick():
    """Reviewed timer: uploads decoded video frames & ticks independent playback without mutating scene data."""
    if not _STATE.active:
        _STATE.timer_running = False
        return None
    uploaded = fcache.cache().pump_uploads(max_uploads=6)
    if uploaded or _STATE.playing:
        _tag_view3d_redraw()
    return 1.0 / 30.0


def _ensure_timer():
    if not bpy.app.background and not bpy.app.timers.is_registered(_tick):
        _STATE.timer_running = True
        bpy.app.timers.register(_tick, first_interval=1.0 / 30.0)


def _cached_doc_for_scene(scene):
    raw = scene.get(dd.SCENE_PROP)
    key = (scene.as_pointer(), raw if isinstance(raw, str) else None)
    if _STATE.cached_doc is not None and _STATE.cached_raw_key == key and key[1] is not None:
        return _STATE.cached_doc
    doc = dd.load_deck_doc(raw)
    _STATE.cached_raw_key = key
    _STATE.cached_doc = doc
    return doc


def _find_view3d_window_target(preferred_area_ptr=0):
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return None
    fallback = None
    for win in wm.windows:
        scr = getattr(win, "screen", None)
        if scr is None:
            continue
        for area in scr.areas:
            if area.type != "VIEW_3D":
                continue
            for region in area.regions:
                if region.type == "WINDOW":
                    if preferred_area_ptr and area.as_pointer() == preferred_area_ptr:
                        return win, area, region
                    if fallback is None:
                        fallback = (win, area, region)
    return fallback


def _region_under_mouse(context, event):
    """Resolve the ``VIEW_3D`` ``WINDOW`` region containing ``(event.mouse_x, event.mouse_y)``."""
    mx_w = getattr(event, "mouse_x", None)
    my_w = getattr(event, "mouse_y", None)
    scr = getattr(context, "screen", None)
    if _STATE.drag_mode and _STATE.area_ptr and scr is not None and mx_w is not None and my_w is not None:
        for area in scr.areas:
            if area.type == "VIEW_3D" and area.as_pointer() == _STATE.area_ptr:
                for region in area.regions:
                    if region.type == "WINDOW":
                        return area.as_pointer(), region, float(mx_w - region.x), float(my_w - region.y)
    if scr is not None and mx_w is not None and my_w is not None:
        for area in scr.areas:
            if area.type != "VIEW_3D":
                continue
            for region in area.regions:
                if region.type != "WINDOW":
                    continue
                rx, ry = region.x, region.y
                if rx <= mx_w < rx + region.width and ry <= my_w < ry + region.height:
                    return area.as_pointer(), region, float(mx_w - rx), float(my_w - ry)
    area = getattr(context, "area", None)
    reg = getattr(context, "region", None)
    if area is not None and area.type == "VIEW_3D" and reg is not None and reg.type == "WINDOW":
        return area.as_pointer(), reg, float(event.mouse_region_x), float(event.mouse_region_y)
    return 0, None, 0.0, 0.0


def _resolve_clip_frame(clip, scene):
    cid = str(clip.get("id") or "")
    sync_mode = str(clip.get("sync_mode", "TIMELINE")).upper()
    in_f = max(0, int(clip.get("in_frame", 0) or 0))
    total = max(1, int(clip.get("frame_count", 1) or 1))
    out_f = (total - 1) if clip.get("out_frame") is None else max(in_f, min(total - 1, int(clip["out_frame"])))

    if cid in _STATE.scrub_target_frames:
        cur_scene_f = int(scene.frame_current) if scene is not None else 1
        saved_scene_f = _STATE.scrub_scene_frames.get(cid)
        # In TIMELINE mode, release transient scrub override once Blender's playhead moves (unless actively dragging).
        if sync_mode == "TIMELINE" and _STATE.drag_mode != "SCRUB" and saved_scene_f is not None and cur_scene_f != saved_scene_f:
            _STATE.scrub_target_frames.pop(cid, None)
            _STATE.scrub_scene_frames.pop(cid, None)
        else:
            scrub_f = max(0, min(total - 1, int(_STATE.scrub_target_frames[cid])))
            if _STATE.step_delta:
                scrub_f = timing.wrap_clip_offset(
                    in_f, out_f, (scrub_f - in_f) + _STATE.step_delta, loop_mode=clip.get("loop_mode", "LOOP"),
                )
            return scrub_f

    if sync_mode == "INDEPENDENT":
        if cid in _STATE.play_origin_frames:
            orig_f = max(in_f, min(out_f, int(_STATE.play_origin_frames[cid])))
            if _STATE.playing:
                dt = max(0.0, time.monotonic() - float(_STATE.play_origin_times.get(cid, _STATE.started_at)))
                df = int(math.floor(dt * float(clip.get("fps", 24.0) or 24.0) * float(clip.get("speed", 1.0) or 1.0)))
                base_f = timing.wrap_clip_offset(in_f, out_f, (orig_f - in_f) + df, loop_mode=clip.get("loop_mode", "LOOP"))
            else:
                base_f = orig_f
        else:
            elapsed = (time.monotonic() - _STATE.started_at) if _STATE.playing else _STATE.paused_elapsed
            base_f = timing.map_elapsed_seconds_to_clip_frame(
                elapsed,
                clip_fps=clip.get("fps", 24.0), clip_frame_count=total,
                in_frame=in_f, out_frame=out_f,
                speed=clip.get("speed", 1.0), loop_mode=clip.get("loop_mode", "LOOP"),
            )
    else:
        fps = float(scene.render.fps) if scene is not None else 24.0
        fps_base = float(scene.render.fps_base) if scene is not None else 1.0
        base_f = timing.map_scene_frame_to_clip_frame(
            int(scene.frame_current) if scene is not None else 1,
            scene_fps=fps, scene_fps_base=fps_base,
            clip_fps=clip.get("fps", 24.0), clip_frame_count=total,
            in_frame=in_f, out_frame=out_f,
            sync_frame=clip.get("sync_frame", 1), speed=clip.get("speed", 1.0),
            timing_mode=clip.get("timing_mode", "REAL_TIME"), loop_mode=clip.get("loop_mode", "LOOP"),
        )
    if _STATE.step_delta:
        return timing.wrap_clip_offset(in_f, out_f, (base_f - in_f) + _STATE.step_delta, loop_mode=clip.get("loop_mode", "LOOP"))
    return base_f


def _draw_deck():
    if not _STATE.active:
        return
    ctx = bpy.context
    region = getattr(ctx, "region", None)
    scene = getattr(ctx, "scene", None)
    if region is None or scene is None:
        return
    scale = float(getattr(ctx.preferences.system, "ui_scale", 1.0))
    doc = _cached_doc_for_scene(scene)
    ov_draw.draw_deck_overlay(_STATE, scene, region, scale, doc, _blend_dir(), _resolve_clip_frame)


def close_deck(*_args):
    _STATE.active = False
    _STATE.timer_running = False
    _STATE.modal_running = False
    _STATE.modal_gen += 1
    _STATE.drag_mode = ""
    _STATE.drag_preview_rect = None
    _STATE.pan_preview_xy = None
    _STATE.plumb_preview_x = None
    _STATE.scrub_target_frames.clear()
    _STATE.scrub_scene_frames.clear()
    _STATE.scrub_orig_entry = None
    _STATE.live_stroke_pts = []
    _STATE.hover_footer_idx = -1
    _STATE.cached_doc = None
    _STATE.cached_raw_key = (0, None)
    _STATE.area_ptr = 0
    ov_draw.reset_shader_cache()
    try:
        if bpy.app.timers.is_registered(_tick):
            bpy.app.timers.unregister(_tick)
    except Exception:
        pass
    if _STATE.draw_handle is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_STATE.draw_handle, "WINDOW")
        except Exception:
            pass
        _STATE.draw_handle = None
    fcache.clear_cache()
    _tag_view3d_redraw()


close_deck._bpy_persistent = True


def open_deck(scene=None):
    _STATE.active = True
    _STATE.started_at = time.monotonic() - max(0.0, float(_STATE.paused_elapsed))
    if not bpy.app.background:
        if _STATE.draw_handle is None:
            _STATE.draw_handle = bpy.types.SpaceView3D.draw_handler_add(_draw_deck, (), "WINDOW", "POST_PIXEL")
        _ensure_timer()
        if not _STATE.modal_running:
            target = _find_view3d_window_target()
            ok_modal = False
            try:
                if target is not None:
                    win, area, region = target
                    with bpy.context.temp_override(window=win, area=area, region=region):
                        res = bpy.ops.angelo.motion_ref_deck_overlay("INVOKE_DEFAULT")
                        ok_modal = bool(res & {"RUNNING_MODAL", "FINISHED"})
                else:
                    res = bpy.ops.angelo.motion_ref_deck_overlay("INVOKE_DEFAULT")
                    ok_modal = bool(res & {"RUNNING_MODAL", "FINISHED"})
            except Exception:
                ok_modal = False
            if not ok_modal and not _STATE.modal_running:
                close_deck()
                return False
        _tag_view3d_redraw()
    return True


def toggle_deck(scene=None):
    if _STATE.active:
        close_deck()
        return False
    return open_deck(scene)


class ANGELO_OT_motion_ref_deck_overlay(bpy.types.Operator):
    """Passive 2D GPU Motion Video Reference Deck overlay over the 3D Viewport"""

    bl_idname = "angelo.motion_ref_deck_overlay"
    bl_label = "Motion Reference Deck Overlay"
    bl_description = "Display synchronized multi-clip video/image references over the 3D Viewport"
    bl_options = {"INTERNAL", *modal_options("angelo.motion_ref_deck_overlay")}

    _gen: int = 0

    def invoke(self, context, _event):
        if bpy.app.background:
            _STATE.active = True
            return {"FINISHED"}
        if _STATE.modal_running:
            return {"CANCELLED"}
        area = getattr(context, "area", None)
        reg = getattr(context, "region", None)
        if area is None or area.type != "VIEW_3D" or reg is None or reg.type != "WINDOW":
            if _find_view3d_window_target() is None:
                _STATE.active = False
                return {"CANCELLED"}
        _STATE.modal_gen += 1
        self._gen = _STATE.modal_gen
        _STATE.active = True
        _STATE.modal_running = True
        if _STATE.draw_handle is None:
            _STATE.draw_handle = bpy.types.SpaceView3D.draw_handler_add(_draw_deck, (), "WINDOW", "POST_PIXEL")
        _ensure_timer()
        context.window_manager.modal_handler_add(self)
        _tag_view3d_redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if not _STATE.active or self._gen != _STATE.modal_gen:
            if self._gen == _STATE.modal_gen:
                _STATE.modal_running = False
                close_deck()
            return {"FINISHED"}
        aptr, region, mx, my = _region_under_mouse(context, event)
        if region is None:
            if not _STATE.drag_mode:
                return {"PASS_THROUGH"}
            target = _find_view3d_window_target(_STATE.area_ptr)
            if target is None:
                return {"PASS_THROUGH"}
            aptr, region = target[1].as_pointer(), target[2]
            mx = float(getattr(event, "mouse_x", 0) - region.x)
            my = float(getattr(event, "mouse_y", 0) - region.y)
        if not _STATE.drag_mode and aptr:
            _STATE.area_ptr = aptr
        scale = float(getattr(context.preferences.system, "ui_scale", 1.0))
        res = ov_in.handle_modal_event(
            _STATE, context, event, region.width, region.height, scale,
            mx=mx, my=my, cached_doc=_cached_doc_for_scene(context.scene) if context.scene else None,
            set_playing_fn=set_playing,
        )
        if res == "FINISHED":
            if self._gen == _STATE.modal_gen:
                _STATE.modal_running = False
                close_deck()
            return {"FINISHED"}
        if res == "RUNNING_MODAL":
            _tag_view3d_redraw()
        return {res}

    def cancel(self, _context):
        if self._gen == _STATE.modal_gen:
            _STATE.modal_running = False
            close_deck()


class ANGELO_OT_motion_ref_deck_add_file(bpy.types.Operator):
    """Browse and add a video or image clip to the Motion Video Reference Deck"""

    bl_idname = "angelo.motion_ref_deck_add_file"
    bl_label = "Add Reference Video / Image"
    bl_description = "Add an MP4/MOV/MKV/WebM/AVI/GIF/PNG/JPG/WEBP/BMP/TIFF clip to the active Ref Deck board"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(subtype="FILE_PATH")
    filter_glob: StringProperty(
        default="*.mp4;*.mov;*.m4v;*.mkv;*.webm;*.avi;*.gif;*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tif;*.tiff",
        options={"HIDDEN"},
    )

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from types import SimpleNamespace
        from .ops import apply_motion_ref_deck_ops
        rec = apply_motion_ref_deck_ops(
            SimpleNamespace(scene=context.scene, view_layer=context.view_layer),
            {"kind": "motion_ref_deck_ops", "parameters": {"operation": "CLIP_ADD", "filepath": self.filepath}},
        )
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or "Could not add reference clip"))
            return {"CANCELLED"}
        open_deck(context.scene)
        self.report({"INFO"}, str(rec.get("message") or "Added reference clip"))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_motion_ref_deck_overlay,
    ANGELO_OT_motion_ref_deck_add_file,
)


def register():
    from ... import app_hooks
    app_hooks.add_handler(bpy.app.handlers.load_pre, close_deck)
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    close_deck()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    from ... import app_hooks
    app_hooks.remove_handler(bpy.app.handlers.load_pre, close_deck)
