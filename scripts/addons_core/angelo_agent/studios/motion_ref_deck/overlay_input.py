# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Passive mouse/keyboard event router for the Motion Video Reference Deck 2D GPU overlay."""

import copy
import math

from ...ui_text import is_rtl
from . import annotate_math as am, deck_doc as dd, layout_math as lm

DRAW_TOOLS = ("FREEHAND", "LINE", "ARROW", "ARC", "TRAJECTORY", "TEXT")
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


def _clip_dims(state, clip):
    dims = getattr(state, "last_clip_dims", None)
    if isinstance(dims, dict) and clip.get("id") in dims:
        tw, th = dims[clip["id"]]
        if tw and th:
            return int(tw), int(th)
    return int(clip.get("width", 16) or 16), int(clip.get("height", 9) or 9)


def _cancel_drag(state, *, restore_scrub=False, set_playing_fn=None):
    if restore_scrub and getattr(state, "scrub_orig_entry", None) is not None:
        entry = state.scrub_orig_entry
        cid, had_t, old_t, had_s, old_s = entry[:5]
        had_last = entry[5] if len(entry) > 5 else False
        old_last = entry[6] if len(entry) > 6 else None
        old_playing = entry[7] if len(entry) > 7 else None
        old_step = entry[8] if len(entry) > 8 else None
        tmap = getattr(state, "scrub_target_frames", None)
        smap = getattr(state, "scrub_scene_frames", None)
        if isinstance(tmap, dict):
            if had_t:
                tmap[cid] = old_t
            else:
                tmap.pop(cid, None)
        if isinstance(smap, dict):
            if had_s:
                smap[cid] = old_s
            else:
                smap.pop(cid, None)
        lmap = getattr(state, "last_clip_frames", None)
        if isinstance(lmap, dict):
            if had_last:
                lmap[cid] = old_last
            else:
                lmap.pop(cid, None)
        if old_step is not None:
            state.step_delta = int(old_step)
        if old_playing is not None and bool(old_playing) != bool(getattr(state, "playing", False)):
            if set_playing_fn is not None:
                set_playing_fn(bool(old_playing))
            else:
                state.playing = bool(old_playing)
    state.drag_mode = ""
    state.drag_preview_rect = None
    state.pan_preview_xy = None
    if hasattr(state, "plumb_preview_x"):
        state.plumb_preview_x = None
    if hasattr(state, "scrub_orig_entry"):
        state.scrub_orig_entry = None
    state.live_stroke_pts = []


def _cancel_text_edit(state):
    if hasattr(state, "text_edit_active"):
        state.text_edit_active = False
        state.text_edit_buf = ""
        state.text_edit_annot_id = ""
        state.text_edit_uv = None


def _apply_absolute_scrub(state, clip, scene, frac, *, set_playing_fn=None):
    """Seek ``clip`` directly to an absolute source frame within its A-B range without relative step drift."""
    tot = max(1, int(clip.get("frame_count", 1) or 1))
    in_f = max(0, min(tot - 1, int(clip.get("in_frame", 0) or 0)))
    out_f = (tot - 1) if clip.get("out_frame") is None else max(in_f, min(tot - 1, int(clip["out_frame"])))
    raw_f = int(round(max(0.0, min(1.0, float(frac))) * max(0, tot - 1)))
    want_f = max(in_f, min(out_f, raw_f))
    cid = str(clip["id"])
    if not isinstance(getattr(state, "scrub_target_frames", None), dict):
        state.scrub_target_frames = {}
    if not isinstance(getattr(state, "scrub_scene_frames", None), dict):
        state.scrub_scene_frames = {}
    state.scrub_target_frames[cid] = want_f
    state.scrub_scene_frames[cid] = int(getattr(scene, "frame_current", 1))
    state.last_clip_frames[cid] = want_f
    state.step_delta = 0
    if isinstance(getattr(state, "play_origin_frames", None), dict):
        state.play_origin_frames[cid] = want_f
    if str(clip.get("sync_mode", "TIMELINE")).upper() == "INDEPENDENT" and getattr(state, "playing", False):
        if set_playing_fn is not None:
            set_playing_fn(False)
        else:
            state.playing = False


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

    # Inline editable TEXT beat-note typing mode (Unicode/IME friendly, zero popup dependency).
    if getattr(state, "text_edit_active", False):
        if event.value == "PRESS":
            if event.type in ("ESC", "RIGHTMOUSE"):
                _cancel_text_edit(state)
                return "RUNNING_MODAL"
            if event.type in ("RET", "NUMPAD_ENTER"):
                note_clean = dd._sanitize_text_note(state.text_edit_buf)
                if note_clean:
                    mut = copy.deepcopy(doc)
                    mut_clip = _clip_for_cell(dd.get_board(mut), state.text_edit_cell_idx)
                    if mut_clip is not None:
                        annots = mut_clip.setdefault("annotations", [])
                        edit_aid = str(getattr(state, "text_edit_annot_id", "") or "")
                        existing_a = next((a for a in annots if a.get("id") == edit_aid), None) if edit_aid else None
                        if existing_a is not None:
                            existing_a["text"] = note_clean
                            _commit_doc(scene, mut, "Ref Deck Edit Beat Note")
                        elif len(annots) < dd.MAX_ANNOTATIONS_PER_CLIP and state.text_edit_uv:
                            aid = dd._unique_id({a["id"] for a in annots}, "note", "ann")
                            annots.append({
                                "id": aid,
                                "tool": "TEXT",
                                "frame": int(state.text_edit_frame),
                                "hold_frames": 1,
                                "onion_before": 2,
                                "onion_after": 2,
                                "color_rgba": [1.0, 0.85, 0.15, 1.0],
                                "stroke_width": 2.5,
                                "points": am.normalize_points([state.text_edit_uv]),
                                "text": note_clean,
                            })
                            _commit_doc(scene, mut, "Ref Deck Beat Note")
                _cancel_text_edit(state)
                return "RUNNING_MODAL"
            if event.type == "BACK_SPACE":
                state.text_edit_buf = state.text_edit_buf[:-1]
                return "RUNNING_MODAL"
            ch = getattr(event, "unicode", "") or ""
            if ch and ord(ch) >= 32 and len(state.text_edit_buf) < dd.MAX_TEXT_ANNOT_CHARS:
                state.text_edit_buf += ch
                return "RUNNING_MODAL"
        return "RUNNING_MODAL"

    # ESC or RIGHTMOUSE cancels any in-flight drag/resize/pan/draw/plumb/scrub cleanly.
    if state.drag_mode and event.type in ("ESC", "RIGHTMOUSE") and event.value == "PRESS":
        _cancel_drag(state, restore_scrub=(state.drag_mode == "SCRUB"), set_playing_fn=set_playing_fn)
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

    if state.drag_mode == "SCRUB":
        srect = lm.scrub_bar_rect(deck_rect, scale=scale)
        sx, _sy, sw_b, _sh = srect
        t = max(0.0, min(1.0, (mx - sx) / max(sw_b, 1.0)))
        if rtl:
            t = 1.0 - t
        clip = _clip_for_cell(board, state.selected_cell)
        if clip is not None:
            _apply_absolute_scrub(state, clip, scene, t, set_playing_fn=set_playing_fn)
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            _cancel_drag(state)
        return "RUNNING_MODAL"

    if state.drag_mode == "PLUMB":
        clip = _clip_for_cell(board, state.pan_cell_idx)
        if clip is not None and 0 <= state.pan_cell_idx < len(cells):
            cw_d, ch_d = _clip_dims(state, clip)
            pic_rect = lm.fit_picture_rect(
                cells[state.pan_cell_idx], cw_d, ch_d,
                zoom=clip.get("zoom", 1.0), pan_xy=clip.get("pan_xy", (0.0, 0.0)),
            )
            uv = lm.pixel_to_unflipped_norm(
                mx, pic_rect[1] + 0.5 * pic_rect[3], pic_rect,
                flip_h=bool(clip.get("flip_h")), flip_v=False,
            )
            if event.type == "MOUSEMOVE":
                if uv is not None:
                    state.plumb_preview_x = round(float(uv[0]), 4)
                return "RUNNING_MODAL"
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                final_x = round(float(uv[0]), 4) if uv is not None else getattr(state, "plumb_preview_x", None)
                if final_x is not None:
                    mut = copy.deepcopy(doc)
                    mut_clip = _clip_for_cell(dd.get_board(mut), state.pan_cell_idx)
                    if mut_clip is not None:
                        mut_clip["plumb_x"] = final_x
                        _commit_doc(scene, mut, "Ref Deck Plumb Line")
                _cancel_drag(state)
                return "RUNNING_MODAL"
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            _cancel_drag(state)
            return "RUNNING_MODAL"

    if state.drag_mode == "DRAW":
        clip = _clip_for_cell(board, state.draw_cell_idx)
        if clip is not None and 0 <= state.draw_cell_idx < len(cells):
            cw_d, ch_d = _clip_dims(state, clip)
            pic_rect = lm.fit_picture_rect(
                cells[state.draw_cell_idx], cw_d, ch_d,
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
            min_pts = 1 if str(state.draw_tool or "").upper() == "TEXT" else 2
            if clip is not None and len(state.live_stroke_pts) >= min_pts:
                mut = copy.deepcopy(doc)
                mut_clip = _clip_for_cell(dd.get_board(mut), state.draw_cell_idx)
                if mut_clip is not None:
                    annots = mut_clip.setdefault("annotations", [])
                    if len(annots) < dd.MAX_ANNOTATIONS_PER_CLIP:
                        aid = dd._unique_id({a["id"] for a in annots}, "stroke", "ann")
                        rec = {
                            "id": aid,
                            "tool": state.draw_tool,
                            "frame": int(state.draw_frame),
                            "hold_frames": 1,
                            "onion_before": 2,
                            "onion_after": 2,
                            "color_rgba": [1.0, 0.85, 0.15, 1.0],
                            "stroke_width": 2.5,
                            "points": am.normalize_points(state.live_stroke_pts),
                        }
                        if str(state.draw_tool or "").upper() == "TEXT":
                            rec["text"] = f"Beat f{int(state.draw_frame)}"
                        annots.append(rec)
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

    # Deck-local hotkeys (consumed ONLY while cursor hovers inside the deck, unmodified, non-repeat).
    no_mods = not (
        bool(getattr(event, "ctrl", False))
        or bool(getattr(event, "alt", False))
        or bool(getattr(event, "shift", False))
        or bool(getattr(event, "oskey", False))
    )
    if (
        event.value == "PRESS"
        and no_mods
        and not bool(getattr(event, "is_repeat", False))
        and event.type in ("LEFT_BRACKET", "RIGHT_BRACKET", "G", "V")
    ):
        mut = copy.deepcopy(doc)
        clip = _clip_for_cell(dd.get_board(mut), state.selected_cell)
        if clip is not None:
            cur_f = int(state.last_clip_frames.get(clip["id"], clip.get("in_frame", 0)))
            tot = max(1, int(clip.get("frame_count", 1) or 1))
            if event.type == "LEFT_BRACKET":
                clip["in_frame"] = max(0, min(tot - 1, cur_f))
                if clip.get("out_frame") is not None and int(clip["out_frame"]) < clip["in_frame"]:
                    clip["out_frame"] = clip["in_frame"]
                _commit_doc(scene, mut, "Ref Deck Set In")
            elif event.type == "RIGHT_BRACKET":
                in_f = int(clip.get("in_frame", 0))
                clip["out_frame"] = max(in_f, min(tot - 1, cur_f))
                _commit_doc(scene, mut, "Ref Deck Set Out")
            elif event.type == "G":
                cur_g = str(clip.get("guide_mode", "NONE")).upper()
                idx_g = am.GUIDE_MODES.index(cur_g) if cur_g in am.GUIDE_MODES else 0
                clip["guide_mode"] = am.GUIDE_MODES[(idx_g + 1) % len(am.GUIDE_MODES)]
                _commit_doc(scene, mut, "Ref Deck Guide")
            elif event.type == "V":
                clip["grayscale"] = not bool(clip.get("grayscale", False))
                _commit_doc(scene, mut, "Ref Deck Grayscale")
        return "RUNNING_MODAL"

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
                        cid_r = str(clip["id"])
                        if isinstance(getattr(state, "scrub_target_frames", None), dict):
                            state.scrub_target_frames.pop(cid_r, None)
                        if isinstance(getattr(state, "scrub_scene_frames", None), dict):
                            state.scrub_scene_frames.pop(cid_r, None)
                        if isinstance(getattr(state, "play_origin_frames", None), dict):
                            state.play_origin_frames.pop(cid_r, None)
                        clip["zoom"] = 1.0
                        clip["pan_xy"] = [0.0, 0.0]
                        _commit_doc(scene, mut, "Ref Deck Reset View")
            return "RUNNING_MODAL"
        if zone == "SCRUB":
            state.drag_mode = "SCRUB"
            clip = _clip_for_cell(board, state.selected_cell)
            if clip is not None:
                cid = str(clip["id"])
                tmap = getattr(state, "scrub_target_frames", None) or {}
                smap = getattr(state, "scrub_scene_frames", None) or {}
                lmap = getattr(state, "last_clip_frames", None) or {}
                state.scrub_orig_entry = (
                    cid, cid in tmap, tmap.get(cid), cid in smap, smap.get(cid),
                    cid in lmap, lmap.get(cid), bool(getattr(state, "playing", False)), int(getattr(state, "step_delta", 0)),
                )
                _apply_absolute_scrub(state, clip, scene, float(detail), set_playing_fn=set_playing_fn)
            return "RUNNING_MODAL"
        if zone == "CELL":
            state.selected_cell = int(detail)
            clip = _clip_for_cell(board, detail)
            if clip is not None and str(clip.get("guide_mode", "NONE")).upper() == "PLUMB_LINE":
                cw_d, ch_d = _clip_dims(state, clip)
                pic_rect = lm.fit_picture_rect(
                    cells[detail], cw_d, ch_d,
                    zoom=clip.get("zoom", 1.0), pan_xy=clip.get("pan_xy", (0.0, 0.0)),
                )
                px_norm = float(clip.get("plumb_x", 0.5))
                plumb_segs = am.build_guide_segments("PLUMB_LINE", pic_rect, plumb_x=px_norm, flip_h=bool(clip.get("flip_h")))
                near_plumb = bool(plumb_segs) and abs(mx - plumb_segs[0][0][0]) <= 12.0 * scale
                if bool(getattr(event, "alt", False)) or (near_plumb and not state.draw_enabled):
                    state.drag_mode = "PLUMB"
                    state.pan_cell_idx = int(detail)
                    state.plumb_preview_x = px_norm
                    return "RUNNING_MODAL"
            if clip is not None and state.draw_enabled:
                cw_d, ch_d = _clip_dims(state, clip)
                pic_rect = lm.fit_picture_rect(
                    cells[detail], cw_d, ch_d,
                    zoom=clip.get("zoom", 1.0), pan_xy=clip.get("pan_xy", (0.0, 0.0)),
                )
                uv = lm.pixel_to_unflipped_norm(
                    mx, my, pic_rect, flip_h=bool(clip.get("flip_h")), flip_v=bool(clip.get("flip_v")),
                )
                if uv is not None:
                    cur_f = int(state.last_clip_frames.get(clip["id"], 0))
                    if str(state.draw_tool or "").upper() == "TEXT":
                        # Click near an existing visible TEXT beat note to edit it; otherwise create a new editable note.
                        hit_ann = None
                        for ann in clip.get("annotations") or ():
                            if str(ann.get("tool") or "").upper() != "TEXT":
                                continue
                            vis, _, _ = am.annotation_visibility_alpha(ann, cur_f)
                            pts_a = ann.get("points") or ()
                            if vis and pts_a:
                                ax, ay = am.unflipped_norm_to_pixel(
                                    pts_a[0][0], pts_a[0][1], pic_rect,
                                    flip_h=bool(clip.get("flip_h")), flip_v=bool(clip.get("flip_v")),
                                )
                                if math.hypot(mx - ax, my - ay) <= 24.0 * scale or (ax <= mx <= ax + 110.0 * scale and abs(my - ay) <= 16.0 * scale):
                                    hit_ann = ann
                                    break
                        state.text_edit_active = True
                        state.text_edit_cell_idx = int(detail)
                        state.text_edit_frame = cur_f
                        if hit_ann is not None:
                            state.text_edit_annot_id = str(hit_ann.get("id") or "")
                            state.text_edit_buf = str(hit_ann.get("text") or "")
                            state.text_edit_uv = list(hit_ann["points"][0])
                        else:
                            state.text_edit_annot_id = ""
                            state.text_edit_buf = ""
                            state.text_edit_uv = [uv[0], uv[1]]
                        return "RUNNING_MODAL"
                    state.drag_mode = "DRAW"
                    state.draw_cell_idx = int(detail)
                    state.draw_frame = cur_f
                    state.live_stroke_pts = [[uv[0], uv[1]]]
            return "RUNNING_MODAL"

    return "PASS_THROUGH"
