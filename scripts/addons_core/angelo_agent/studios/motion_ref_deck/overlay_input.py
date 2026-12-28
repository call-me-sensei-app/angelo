# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Passive mouse/keyboard event router for the Motion Video Reference Deck 2D GPU overlay."""

import copy
import math

from ...ui_text import is_rtl
from . import annotate_math as am, deck_doc as dd, layout_math as lm

DRAW_TOOLS = ("FREEHAND", "LINE", "ARROW", "ARC", "TRAJECTORY")
FOOTER_COUNT = 8


def _clip_for_cell(board, cell_idx):
    clips = dd.filter_clips_by_tag(board)
    if 0 <= int(cell_idx) < len(clips):
        return clips[int(cell_idx)]
    return None


def _commit_doc(scene, doc, undo_label):
    scene[dd.SCENE_PROP] = dd.dump_deck_doc(doc)
    try:
        import bpy
        bpy.ops.ed.undo_push(message=undo_label)
    except Exception:
        pass


def _cancel_drag(state):
    state.drag_mode = ""
    state.drag_preview_rect = None
    state.pan_preview_xy = None
    state.live_stroke_pts = []


def _footer_slot_from_x(mx, deck_rect, scale, rtl):
    dx, _dy, dw, _dh = deck_rect
    pad = 14.0 * scale
    usable = max(1.0, dw - pad)
    local_x = (mx - (dx + pad)) if rtl else (mx - dx)
    if local_x < 0.0 or local_x > usable:
        return -1
    raw_idx = int(min(FOOTER_COUNT - 1, max(0, (local_x / usable) * FOOTER_COUNT)))
    return (FOOTER_COUNT - 1 - raw_idx) if rtl else raw_idx


def handle_modal_event(
    state, context, event, region_w, region_h, scale,
    *, mx=None, my=None, cached_doc=None, set_playing_fn=None,
):
    """Process one Blender modal event; returns ``'RUNNING_MODAL'``, ``'PASS_THROUGH'``, or ``'FINISHED'``."""
    scene = context.scene
    if scene is None:
        return "FINISHED"
    doc = cached_doc if cached_doc is not None else dd.load_deck_doc(scene.get(dd.SCENE_PROP))
    board = dd.get_board(doc)
    active_rect = state.drag_preview_rect if state.drag_preview_rect is not None else doc["overlay_rect"]
    deck_rect = lm.deck_pixel_rect(active_rect, region_w, region_h, scale=scale)
    cells = lm.compute_grid_cells(deck_rect, board.get("grid_mode", "2X2"), scale=scale)
    mx = float(event.mouse_region_x if mx is None else mx)
    my = float(event.mouse_region_y if my is None else my)
    rtl = is_rtl()

    # ESC or RIGHTMOUSE cancels any in-flight drag/resize/pan/draw cleanly.
    if state.drag_mode and event.type in ("ESC", "RIGHTMOUSE") and event.value == "PRESS":
        _cancel_drag(state)
        return "RUNNING_MODAL"

    if state.drag_mode == "MOVE":
        if event.type == "MOUSEMOVE":
            dx = (mx - state.drag_start_xy[0]) / max(float(region_w), 1.0)
            dy = (my - state.drag_start_xy[1]) / max(float(region_h), 1.0)
            ox, oy, ow, oh = state.drag_orig_rect
            state.drag_preview_rect = [
                max(0.0, min(1.0 - ow, ox + dx)),
                max(0.0, min(1.0 - oh, oy + dy)),
                ow,
                oh,
            ]
            return "RUNNING_MODAL"
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            if state.drag_preview_rect is not None:
                mut = copy.deepcopy(doc)
                mut["overlay_rect"] = list(state.drag_preview_rect)
                _commit_doc(scene, mut, "Move Ref Deck")
            _cancel_drag(state)
            return "RUNNING_MODAL"

    if state.drag_mode == "RESIZE":
        if event.type == "MOUSEMOVE":
            dx = (mx - state.drag_start_xy[0]) / max(float(region_w), 1.0)
            dy = (my - state.drag_start_xy[1]) / max(float(region_h), 1.0)
            ox, oy, ow, oh = state.drag_orig_rect
            min_w = min(0.92, (260.0 * scale) / max(float(region_w), 1.0))
            min_h = min(0.92, (200.0 * scale) / max(float(region_h), 1.0))
            top = oy + oh
            nw = max(min_w, min(0.98 - ox, ow + dx))
            nh = max(min_h, min(top - 0.02, oh - dy))
            ny = max(0.02, top - nh)
            state.drag_preview_rect = [ox, ny, nw, nh]
            return "RUNNING_MODAL"
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            if state.drag_preview_rect is not None:
                mut = copy.deepcopy(doc)
                mut["overlay_rect"] = list(state.drag_preview_rect)
                _commit_doc(scene, mut, "Resize Ref Deck")
            _cancel_drag(state)
            return "RUNNING_MODAL"

    if state.drag_mode == "PAN":
        if event.type == "MOUSEMOVE" and 0 <= state.pan_cell_idx < len(cells):
            _cx, _cy, cw, ch = cells[state.pan_cell_idx]
            dx = (mx - state.drag_start_xy[0]) / max(float(cw), 1.0)
            dy = (my - state.drag_start_xy[1]) / max(float(ch), 1.0)
            ox, oy = state.pan_orig_xy
            state.pan_preview_xy = [
                round(max(-4.0, min(4.0, ox + dx)), 4),
                round(max(-4.0, min(4.0, oy + dy)), 4),
            ]
            return "RUNNING_MODAL"
        if event.type in ("MIDDLEMOUSE", "LEFTMOUSE") and event.value == "RELEASE":
            if state.pan_preview_xy is not None:
                mut = copy.deepcopy(doc)
                mut_clip = _clip_for_cell(dd.get_board(mut), state.pan_cell_idx)
                if mut_clip is not None:
                    mut_clip["pan_xy"] = list(state.pan_preview_xy)
                    _commit_doc(scene, mut, "Ref Deck Pan")
            _cancel_drag(state)
            return "RUNNING_MODAL"

    if state.drag_mode == "DRAW":
        clip = _clip_for_cell(board, state.draw_cell_idx)
        if clip is not None and 0 <= state.draw_cell_idx < len(cells):
            pic_rect = lm.fit_picture_rect(
                cells[state.draw_cell_idx],
                clip.get("width", 16), clip.get("height", 9),
                zoom=clip.get("zoom", 1.0), pan_xy=clip.get("pan_xy", (0.0, 0.0)),
            )
            uv = lm.pixel_to_unflipped_norm(
                mx, my, pic_rect, flip_h=bool(clip.get("flip_h")), flip_v=bool(clip.get("flip_v")),
            )
            if event.type == "MOUSEMOVE" and uv is not None:
                if not state.live_stroke_pts or math.hypot(
                    uv[0] - state.live_stroke_pts[-1][0], uv[1] - state.live_stroke_pts[-1][1],
                ) > 0.008:
                    if len(state.live_stroke_pts) < 256:
                        state.live_stroke_pts.append([uv[0], uv[1]])
                return "RUNNING_MODAL"
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            if clip is not None and len(state.live_stroke_pts) >= 2:
                mut = copy.deepcopy(doc)
                mut_clip = _clip_for_cell(dd.get_board(mut), state.draw_cell_idx)
                if mut_clip is not None:
                    annots = mut_clip.setdefault("annotations", [])
                    if len(annots) < dd.MAX_ANNOTATIONS_PER_CLIP:
                        aid = dd._unique_id({a["id"] for a in annots}, "stroke", "ann")
                        annots.append({
                            "id": aid,
                            "tool": state.draw_tool,
                            "frame": int(state.draw_frame),
                            "hold_frames": 1,
                            "onion_before": 2,
                            "onion_after": 2,
                            "color_rgba": [1.0, 0.85, 0.15, 1.0],
                            "stroke_width": 2.5,
                            "points": am.normalize_points(state.live_stroke_pts),
                        })
                        _commit_doc(scene, mut, "Ref Deck Draw-Over")
            _cancel_drag(state)
            return "RUNNING_MODAL"

    zone, detail = lm.hit_test_deck(mx, my, deck_rect, cells, scale=scale, rtl=rtl)
    if event.type == "MOUSEMOVE":
        new_hov = _footer_slot_from_x(mx, deck_rect, scale, rtl) if zone == "FOOTER" else -1
        if new_hov != getattr(state, "hover_footer_idx", -1):
            state.hover_footer_idx = new_hov
            return "RUNNING_MODAL" if zone != "OUTSIDE" else "PASS_THROUGH"
    if zone == "OUTSIDE":
        return "PASS_THROUGH"

    # Mouse wheel inside a cell zooms that clip cleanly.
    if zone == "CELL" and event.type in ("WHEELUPMOUSE", "WHEELDOWNMOUSE"):
        mut = copy.deepcopy(doc)
        clip = _clip_for_cell(dd.get_board(mut), detail)
        if clip is not None:
            factor = 1.12 if event.type == "WHEELUPMOUSE" else (1.0 / 1.12)
            clip["zoom"] = round(max(0.25, min(8.0, float(clip.get("zoom", 1.0)) * factor)), 3)
            _commit_doc(scene, mut, "Ref Deck Zoom")
        return "RUNNING_MODAL"

    # Middle-mouse or Shift+Left drag inside a cell pans zoomed/unzoomed clip cleanly.
    if zone == "CELL" and event.value == "PRESS" and (
        event.type == "MIDDLEMOUSE" or (event.type == "LEFTMOUSE" and bool(getattr(event, "shift", False)))
    ):
        state.selected_cell = int(detail)
        clip = _clip_for_cell(board, detail)
        if clip is not None:
            orig_pan = list(clip.get("pan_xy") or (0.0, 0.0))
            state.drag_mode = "PAN"
            state.pan_cell_idx = int(detail)
            state.drag_start_xy = (mx, my)
            state.pan_orig_xy = [float(orig_pan[0]), float(orig_pan[1])]
            state.pan_preview_xy = [float(orig_pan[0]), float(orig_pan[1])]
        return "RUNNING_MODAL"

    if event.type == "LEFTMOUSE" and event.value == "PRESS":
        if zone == "CLOSE":
            return "FINISHED"
        if zone == "HEADER":
            state.drag_mode = "MOVE"
            state.drag_start_xy = (mx, my)
            state.drag_orig_rect = list(doc["overlay_rect"])
            state.drag_preview_rect = list(doc["overlay_rect"])
            return "RUNNING_MODAL"
        if zone == "RESIZE":
            state.drag_mode = "RESIZE"
            state.drag_start_xy = (mx, my)
            state.drag_orig_rect = list(doc["overlay_rect"])
            state.drag_preview_rect = list(doc["overlay_rect"])
            return "RUNNING_MODAL"
        if zone == "FOOTER":
            idx = _footer_slot_from_x(mx, deck_rect, scale, rtl)
            if idx == 0:
                if set_playing_fn is not None:
                    set_playing_fn(not state.playing)
                else:
                    state.playing = not state.playing
            elif idx == 1:
                state.step_delta -= 1
            elif idx == 2:
                state.step_delta += 1
            elif idx == 3:
                mut = copy.deepcopy(doc)
                clip = _clip_for_cell(dd.get_board(mut), state.selected_cell)
                if clip is not None:
                    clip["flip_h"] = not bool(clip.get("flip_h", False))
                    _commit_doc(scene, mut, "Ref Deck Flip")
            elif idx == 4:
                mut = copy.deepcopy(doc)
                clip = _clip_for_cell(dd.get_board(mut), state.selected_cell)
                if clip is not None:
                    cur_m = str(clip.get("sync_mode", "TIMELINE")).upper()
                    clip["sync_mode"] = "INDEPENDENT" if cur_m == "TIMELINE" else "TIMELINE"
                    _commit_doc(scene, mut, "Ref Deck Sync Mode")
            elif idx == 5:
                state.draw_enabled = not state.draw_enabled
            elif idx == 6:
                cur_t = str(state.draw_tool or "FREEHAND").upper()
                nxt_i = (DRAW_TOOLS.index(cur_t) + 1) % len(DRAW_TOOLS) if cur_t in DRAW_TOOLS else 0
                state.draw_tool = DRAW_TOOLS[nxt_i]
                state.draw_enabled = True
            elif idx == 7:
                mut = copy.deepcopy(doc)
                clip = _clip_for_cell(dd.get_board(mut), state.selected_cell)
                if state.draw_enabled and clip is not None:
                    cur_f = int(state.last_clip_frames.get(clip["id"], 0))
                    clip["annotations"] = [a for a in (clip.get("annotations") or ()) if int(a.get("frame", -1)) != cur_f]
                    _commit_doc(scene, mut, "Ref Deck Clear Frame")
                else:
                    state.step_delta = 0
                    if clip is not None:
                        clip["zoom"] = 1.0
                        clip["pan_xy"] = [0.0, 0.0]
                        _commit_doc(scene, mut, "Ref Deck Reset View")
            return "RUNNING_MODAL"
        if zone == "CELL":
            state.selected_cell = int(detail)
            clip = _clip_for_cell(board, detail)
            if clip is not None and state.draw_enabled:
                pic_rect = lm.fit_picture_rect(
                    cells[detail],
                    clip.get("width", 16), clip.get("height", 9),
                    zoom=clip.get("zoom", 1.0), pan_xy=clip.get("pan_xy", (0.0, 0.0)),
                )
                uv = lm.pixel_to_unflipped_norm(
                    mx, my, pic_rect, flip_h=bool(clip.get("flip_h")), flip_v=bool(clip.get("flip_v")),
                )
                if uv is not None:
                    state.drag_mode = "DRAW"
                    state.draw_cell_idx = int(detail)
                    state.draw_frame = int(state.last_clip_frames.get(clip["id"], 0))
                    state.live_stroke_pts = [[uv[0], uv[1]]]
            return "RUNNING_MODAL"

    return "PASS_THROUGH"
