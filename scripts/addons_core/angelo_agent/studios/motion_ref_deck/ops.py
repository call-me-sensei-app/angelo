# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Operation-dispatched runtime for ``motion_ref_deck_ops`` with full JSON undo-journal rollback."""

import math
import os
from pathlib import Path

from ...refusal_codes import RefusalError
from .._shared.validation import make_error_receipt, make_measured_receipt
from . import annotate_math as am, deck_doc as dd, frame_cache as fcache, frame_source as fs, timing


def _evict_unused_paths(doc, candidate_stored_paths, blend_dir):
    """Close native worker handles for removed clips (prevents Windows file locks)."""
    remaining = set()
    for b in doc.get("boards") or ():
        for c in b.get("clips") or ():
            fp = c.get("filepath") or ""
            if fp:
                try:
                    res = dd.resolve_stored_path(fp, blend_dir=blend_dir)
                    remaining.add(res)
                    remaining.add(os.path.realpath(res))
                except Exception:
                    remaining.add(fp)
    fc = fcache.cache()
    for fp in candidate_stored_paths:
        if not fp:
            continue
        variants = {fp}
        try:
            res = dd.resolve_stored_path(fp, blend_dir=blend_dir)
            variants.add(res)
            variants.add(os.path.realpath(res))
        except Exception:
            pass
        if not (variants & remaining):
            for v in variants:
                fc.evict_path(v)


def _clamp_overlay_selection(board):
    try:
        from . import overlay as deck_ov
        n = len(dd.filter_clips_by_tag(board))
        deck_ov._STATE.selected_cell = max(0, min(deck_ov._STATE.selected_cell, max(0, n - 1)))
    except Exception:
        pass


def _ok_receipt(op, message, *, details=None, scene_changed=True, external_effects=()):
    rec = make_measured_receipt(
        "motion_ref_deck_ops",
        op,
        measured=details or {},
        scene_changed=scene_changed,
        external_effects=external_effects,
    )
    rec["message"] = str(message)
    return rec


def _blend_dir():
    try:
        import bpy
        fp = getattr(bpy.data, "filepath", "") or ""
        return str(Path(fp).resolve().parent) if fp else ""
    except Exception:
        return ""


def _read_doc(scene):
    raw = scene.get(dd.SCENE_PROP) if scene is not None else None
    return dd.load_deck_doc(raw)


def _write_doc_journaled(scene, doc, undo_journal=None):
    had = dd.SCENE_PROP in scene
    prev = scene.get(dd.SCENE_PROP) if had else None
    encoded = dd.dump_deck_doc(doc)
    if undo_journal is not None:
        def _rb(scn=scene, existed=had, old=prev):
            if existed:
                scn[dd.SCENE_PROP] = old
            elif dd.SCENE_PROP in scn:
                del scn[dd.SCENE_PROP]
        undo_journal.append(_rb)
    scene[dd.SCENE_PROP] = encoded


def _clip_summary(clip, scene, blend_dir):
    fps = float(scene.render.fps) if scene is not None else 24.0
    fps_base = float(scene.render.fps_base) if scene is not None else 1.0
    cur_f = int(scene.frame_current) if scene is not None else 1
    mapped = timing.map_scene_frame_to_clip_frame(
        cur_f,
        scene_fps=fps, scene_fps_base=fps_base,
        clip_fps=clip.get("fps", 24.0), clip_frame_count=clip.get("frame_count", 1),
        in_frame=clip.get("in_frame", 0), out_frame=clip.get("out_frame"),
        sync_frame=clip.get("sync_frame", 1), speed=clip.get("speed", 1.0),
        timing_mode=clip.get("timing_mode", "REAL_TIME"), loop_mode=clip.get("loop_mode", "LOOP"),
    )
    visible_f = mapped
    try:
        from . import overlay as deck_ov
        if deck_ov.is_open():
            visible_f = int(deck_ov.visible_clip_frame(clip, scene))
    except Exception:
        visible_f = mapped
    annots = list(clip.get("annotations") or ())
    return {
        "id": clip["id"],
        "label": clip["label"],
        "filepath": clip["filepath"],
        "media_kind": clip.get("media_kind", "VIDEO"),
        "status": fs.check_media_status(clip["filepath"], blend_dir=blend_dir),
        "width": clip.get("width", 0),
        "height": clip.get("height", 0),
        "fps": clip.get("fps", 24.0),
        "frame_count": clip.get("frame_count", 1),
        "mapped_frame": mapped,
        "visible_frame": visible_f,
        "in_frame": clip.get("in_frame", 0),
        "out_frame": clip.get("out_frame"),
        "sync_frame": clip.get("sync_frame", 1),
        "speed": clip.get("speed", 1.0),
        "sync_mode": clip.get("sync_mode", "TIMELINE"),
        "timing_mode": clip.get("timing_mode", "REAL_TIME"),
        "loop_mode": clip.get("loop_mode", "LOOP"),
        "flip_h": bool(clip.get("flip_h", False)),
        "flip_v": bool(clip.get("flip_v", False)),
        "grayscale": bool(clip.get("grayscale", False)),
        "guide_mode": str(clip.get("guide_mode", "NONE")).upper(),
        "plumb_x": float(clip.get("plumb_x", 0.5)),
        "zoom": clip.get("zoom", 1.0),
        "tags": list(clip.get("tags") or ()),
        "annotation_count": len(annots),
        "annotations": [
            {
                "id": a.get("id", ""),
                "tool": a.get("tool", "FREEHAND"),
                "frame": int(a.get("frame", 0)),
                "hold_frames": int(a.get("hold_frames", 1)),
                **({"text": a["text"]} if a.get("text") else {}),
            }
            for a in annots[:32]
        ],
    }


def apply_motion_ref_deck_ops(context, operation):
    """Execute one ``motion_ref_deck_ops`` operation safely (headless + live GUI)."""
    params = operation.get("parameters") or {}
    op = str(params.get("operation") or "INSPECT").upper()
    scene = getattr(context, "scene", None)
    if scene is None:
        return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "No active scene available.")
    uj = getattr(context, "undo_journal", None)
    bdir = _blend_dir()

    try:
        doc = _read_doc(scene)
        req_bid = params.get("board_id")
        is_create = (op == "BOARD_EDIT" and str(params.get("board_action") or "").upper() == "CREATE")
        board = dd.get_board(doc, req_bid, strict=(bool(req_bid) and not is_create))
        if board is None:
            return make_error_receipt(
                "motion_ref_deck_ops", "NOT_FOUND", f"Board {req_bid!r} not found.", field="board_id",
            )

        if op == "INSPECT":
            from . import overlay as deck_ov
            visible = dd.filter_clips_by_tag(board, params.get("tag_filter"))
            return _ok_receipt(
                op,
                f"Deck has {len(doc['boards'])} board(s), {dd.total_clips(doc)} clip(s); active '{board['name']}'.",
                scene_changed=False,
                details={
                    "active_board_id": doc["active_board_id"],
                    "overlay_open": deck_ov.is_open(),
                    "native_movie_decoder": fs.native_movie_module() is not None,
                    "opacity": doc.get("opacity", 0.92),
                    "boards": [
                        {
                            "id": b["id"], "name": b["name"], "grid_mode": b["grid_mode"],
                            "tag_filter": b.get("tag_filter", ""), "clip_count": len(b.get("clips") or ()),
                        }
                        for b in doc["boards"]
                    ],
                    "clips": [_clip_summary(c, scene, bdir) for c in visible],
                },
            )

        if op == "BOARD_EDIT":
            bact = str(params.get("board_action") or "SELECT").upper()
            if bact == "CREATE":
                board = dd.add_board(doc, params.get("board_name") or "Board", grid_mode=params.get("grid_mode") or "2X2")
            elif bact == "RENAME":
                nm = str(params.get("board_name") or "").strip()
                if not nm:
                    return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "board_name is required for RENAME.")
                board["name"] = nm[:64]
            elif bact == "SELECT":
                doc["active_board_id"] = board["id"]
            elif bact == "DELETE":
                if len(doc["boards"]) <= 1:
                    return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "Cannot delete the last remaining board.")
                removed_fps = [c.get("filepath", "") for c in (board.get("clips") or ())]
                doc["boards"] = [b for b in doc["boards"] if b["id"] != board["id"]]
                doc["active_board_id"] = doc["boards"][0]["id"]
                board = doc["boards"][0]
                _evict_unused_paths(doc, removed_fps, bdir)
                _clamp_overlay_selection(board)
            elif bact == "SET_LAYOUT":
                board["grid_mode"] = str(params.get("grid_mode") or board.get("grid_mode") or "2X2").upper()
                if params.get("tag_filter") is not None:
                    board["tag_filter"] = str(params.get("tag_filter") or "").strip()[:48]
                if params.get("opacity") is not None:
                    doc["opacity"] = max(0.1, min(1.0, float(params["opacity"])))
            _write_doc_journaled(scene, doc, undo_journal=uj)
            return _ok_receipt(
                op, f"Updated board '{board['name']}' ({bact}).",
                details={"board_id": board["id"], "grid_mode": board["grid_mode"], "board_count": len(doc["boards"])},
            )

        if op == "CLIP_ADD":
            raw_fp = str(params.get("filepath") or "").strip()
            if not raw_fp:
                return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "CLIP_ADD requires filepath.", field="filepath")
            info = fs.probe_media_file(raw_fp, blend_dir=bdir)
            stored_fp = dd.store_portable_path(info["filepath"], blend_dir=bdir)
            label = str(params.get("label") or "").strip() or Path(info["filepath"]).stem
            rec = dd.add_clip(doc, board, {
                "id": params.get("clip_id"),
                "label": label,
                "filepath": stored_fp,
                "media_kind": info["media_kind"],
                "format": info["format"],
                "width": info["width"],
                "height": info["height"],
                "fps": info["fps"],
                "frame_count": info["frame_count"],
                "in_frame": params.get("in_frame") or 0,
                "out_frame": params.get("out_frame"),
                "sync_frame": params.get("sync_frame", 1),
                "speed": params.get("speed", 1.0),
                "sync_mode": params.get("sync_mode", "TIMELINE"),
                "timing_mode": params.get("timing_mode", "REAL_TIME"),
                "loop_mode": params.get("loop_mode", "LOOP"),
                "flip_h": bool(params.get("flip_h", False)),
                "flip_v": bool(params.get("flip_v", False)),
                "grayscale": bool(params.get("grayscale", False)),
                "guide_mode": str(params.get("guide_mode") or "NONE").upper(),
                "plumb_x": float(params.get("plumb_x", 0.5)),
                "zoom": params.get("zoom", 1.0),
                "pan_xy": params.get("pan_xy", [0.0, 0.0]),
                "tags": params.get("tags") or [],
            })
            _write_doc_journaled(scene, doc, undo_journal=uj)
            return _ok_receipt(
                op,
                f"Added reference clip '{rec['label']}' ({rec['width']}x{rec['height']}, {rec['frame_count']}f).",
                details={"clip": _clip_summary(rec, scene, bdir), "decoder": info["decoder"]},
            )

        if op == "CLIP_SET":
            clip = dd.get_clip(board, params.get("clip_id"))
            if clip is None:
                return make_error_receipt("motion_ref_deck_ops", "NOT_FOUND", f"Clip {params.get('clip_id')!r} not found.")
            cand_in = max(0, int(params["in_frame"])) if params.get("in_frame") is not None else int(clip.get("in_frame", 0))
            cand_out = int(params["out_frame"]) if params.get("out_frame") is not None else clip.get("out_frame")
            if cand_out is not None and int(cand_out) < cand_in:
                return make_error_receipt(
                    "motion_ref_deck_ops", "VALIDATION",
                    f"out_frame ({cand_out}) must be >= in_frame ({cand_in}).", field="out_frame",
                )
            if "label" in params and params["label"] is not None:
                clip["label"] = str(params["label"]).strip()[:64] or clip["id"]
            if params.get("in_frame") is not None:
                clip["in_frame"] = cand_in
            if "out_frame" in params and params["out_frame"] is not None:
                clip["out_frame"] = int(cand_out)
            if params.get("sync_frame") is not None:
                clip["sync_frame"] = int(params["sync_frame"])
            if params.get("speed") is not None:
                spd = float(params["speed"])
                if not math.isfinite(spd):
                    return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "speed must be finite.", field="speed")
                clip["speed"] = max(0.05, min(4.0, spd))
            if params.get("zoom") is not None:
                zm = float(params["zoom"])
                if not math.isfinite(zm):
                    return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "zoom must be finite.", field="zoom")
                clip["zoom"] = max(0.25, min(8.0, zm))
            if params.get("pan_xy") is not None:
                pan = params["pan_xy"]
                if not (isinstance(pan, (list, tuple)) and len(pan) == 2):
                    return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "pan_xy must be [x, y].", field="pan_xy")
                px, py = float(pan[0]), float(pan[1])
                if not (math.isfinite(px) and math.isfinite(py)):
                    return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "pan_xy must be finite.", field="pan_xy")
                clip["pan_xy"] = [max(-4.0, min(4.0, px)), max(-4.0, min(4.0, py))]
            for k in ("sync_mode", "timing_mode", "loop_mode"):
                if params.get(k) is not None:
                    clip[k] = str(params[k]).upper()
            for k in ("flip_h", "flip_v", "grayscale"):
                if params.get(k) is not None:
                    clip[k] = bool(params[k])
            if params.get("guide_mode") is not None:
                gm = str(params["guide_mode"]).upper()
                if gm not in am.GUIDE_MODES:
                    return make_error_receipt(
                        "motion_ref_deck_ops", "VALIDATION", f"Unsupported guide_mode {gm!r}.", field="guide_mode",
                    )
                clip["guide_mode"] = gm
            if params.get("plumb_x") is not None:
                px_val = float(params["plumb_x"])
                if not math.isfinite(px_val):
                    return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "plumb_x must be finite.", field="plumb_x")
                clip["plumb_x"] = max(0.0, min(1.0, px_val))
            if params.get("tags") is not None:
                clip["tags"] = [str(t).strip()[:32] for t in (params["tags"] or ()) if str(t).strip()][:16]
            _write_doc_journaled(scene, doc, undo_journal=uj)
            return _ok_receipt(
                op, f"Updated clip '{clip['label']}'.",
                details={"clip": _clip_summary(clip, scene, bdir)},
            )

        if op == "CLIP_REMOVE":
            cid = str(params.get("clip_id") or "")
            removed_fps = [c.get("filepath", "") for c in board["clips"] if c.get("id") == cid]
            if not removed_fps:
                return make_error_receipt("motion_ref_deck_ops", "NOT_FOUND", f"Clip {cid!r} not found.")
            board["clips"] = [c for c in board["clips"] if c.get("id") != cid]
            _write_doc_journaled(scene, doc, undo_journal=uj)
            _evict_unused_paths(doc, removed_fps, bdir)
            _clamp_overlay_selection(board)
            return _ok_receipt(op, f"Removed clip '{cid}'.", details={"clip_id": cid})

        if op == "PLAYBACK_SET":
            from . import overlay as deck_ov
            prev_playing = deck_ov.is_playing()
            prev_open = deck_ov.is_open()
            ov_act = str(params.get("overlay_action") or "KEEP").upper()
            playing = params.get("playing")
            if uj is not None:
                def _rb_play(ov=deck_ov, old_p=prev_playing, old_o=prev_open, scn=scene):
                    ov.set_playing(old_p)
                    if old_o and not ov.is_open():
                        ov.open_deck(scn)
                    elif not old_o and ov.is_open():
                        ov.close_deck()
                uj.append(_rb_play)
            if playing is not None:
                deck_ov.set_playing(bool(playing))
            doc_changed = False
            if params.get("opacity") is not None:
                doc["opacity"] = max(0.1, min(1.0, float(params["opacity"])))
                doc_changed = True
            if params.get("grid_mode"):
                board["grid_mode"] = str(params["grid_mode"]).upper()
                doc_changed = True
            if doc_changed:
                _write_doc_journaled(scene, doc, undo_journal=uj)
            open_warn = ""
            if ov_act == "OPEN":
                if not deck_ov.open_deck(scene):
                    open_warn = "NO_VIEW_3D"
            elif ov_act == "CLOSE":
                deck_ov.close_deck()
            elif ov_act == "TOGGLE":
                was_open = deck_ov.is_open()
                deck_ov.toggle_deck(scene)
                if not was_open and not deck_ov.is_open():
                    open_warn = "NO_VIEW_3D"
            details = {"overlay_open": deck_ov.is_open(), "playing": deck_ov.is_playing()}
            if open_warn:
                details["warning"] = open_warn
            return _ok_receipt(
                op,
                "Motion Reference Deck overlay requires an open 3D Viewport." if open_warn else "Updated Motion Reference Deck playback state.",
                scene_changed=doc_changed,
                details=details,
            )

        if op == "ANNOTATE":
            clip = dd.get_clip(board, params.get("clip_id"))
            if clip is None:
                return make_error_receipt("motion_ref_deck_ops", "NOT_FOUND", f"Clip {params.get('clip_id')!r} not found.")
            aact = str(params.get("annot_action") or "ADD").upper()
            annots = clip.setdefault("annotations", [])
            if aact == "ADD":
                if len(annots) >= dd.MAX_ANNOTATIONS_PER_CLIP:
                    return make_error_receipt("motion_ref_deck_ops", "LIMIT_EXCEEDED", "Annotation limit reached for clip.")
                pts = am.normalize_points(params.get("points"))
                if not pts:
                    return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "ANNOTATE ADD requires points.")
                aid = dd._unique_id({a["id"] for a in annots}, params.get("annot_id") or "ann", "ann")
                raw_col = params.get("color_rgba")
                if raw_col is None:
                    col = [1.0, 0.85, 0.15, 1.0]
                else:
                    if not (isinstance(raw_col, (list, tuple)) and len(raw_col) == 4):
                        return make_error_receipt(
                            "motion_ref_deck_ops", "VALIDATION", "color_rgba must have 4 components [r, g, b, a].",
                            field="color_rgba",
                        )
                    col = [float(c) for c in raw_col]
                    if not all(math.isfinite(c) for c in col):
                        return make_error_receipt(
                            "motion_ref_deck_ops", "VALIDATION", "color_rgba values must be finite.", field="color_rgba",
                        )
                    col = [max(0.0, min(1.0, c)) for c in col]
                sw = float(params.get("stroke_width", 2.5))
                if not math.isfinite(sw):
                    return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "stroke_width must be finite.", field="stroke_width")
                tool_name = str(params.get("tool") or "FREEHAND").upper()
                note_text = dd._sanitize_text_note(params.get("text"))
                if tool_name == "TEXT" and not note_text:
                    return make_error_receipt(
                        "motion_ref_deck_ops", "VALIDATION", "ANNOTATE ADD with tool='TEXT' requires non-empty text.",
                        field="text",
                    )
                csum = _clip_summary(clip, scene, bdir)
                rec = {
                    "id": aid,
                    "tool": tool_name,
                    "frame": int(params.get("frame") if params.get("frame") is not None else csum["visible_frame"]),
                    "hold_frames": max(1, min(dd.MAX_HOLD_FRAMES, int(params.get("hold_frames", 1)))),
                    "onion_before": max(0, min(dd.MAX_ONION_FRAMES, int(params.get("onion_before", 2)))),
                    "onion_after": max(0, min(dd.MAX_ONION_FRAMES, int(params.get("onion_after", 2)))),
                    "color_rgba": col,
                    "stroke_width": max(dd.MIN_STROKE_WIDTH, min(dd.MAX_STROKE_WIDTH, sw)),
                    "points": pts,
                }
                if note_text:
                    rec["text"] = note_text
                annots.append(rec)
                _write_doc_journaled(scene, doc, undo_journal=uj)
                return _ok_receipt(
                    op, f"Added {rec['tool']} annotation '{aid}' at frame {rec['frame']}.",
                    details={"annotation": rec, "annotation_count": len(annots)},
                )
            if aact == "UPDATE":
                aid = str(params.get("annot_id") or "").strip()
                target_a = next((a for a in annots if a.get("id") == aid), None)
                if target_a is None:
                    return make_error_receipt("motion_ref_deck_ops", "NOT_FOUND", f"Annotation {aid!r} not found.", field="annot_id")
                if params.get("text") is not None:
                    note_text = dd._sanitize_text_note(params.get("text"))
                    if str(target_a.get("tool", "")).upper() == "TEXT" and not note_text:
                        return make_error_receipt(
                            "motion_ref_deck_ops", "VALIDATION", "TEXT annotation requires non-empty text.", field="text",
                        )
                    target_a["text"] = note_text
                if params.get("points"):
                    pts = am.normalize_points(params.get("points"))
                    if pts:
                        target_a["points"] = pts
                if params.get("frame") is not None:
                    target_a["frame"] = max(0, int(params["frame"]))
                if params.get("hold_frames") is not None:
                    target_a["hold_frames"] = max(1, min(dd.MAX_HOLD_FRAMES, int(params["hold_frames"])))
                if params.get("onion_before") is not None:
                    target_a["onion_before"] = max(0, min(dd.MAX_ONION_FRAMES, int(params["onion_before"])))
                if params.get("onion_after") is not None:
                    target_a["onion_after"] = max(0, min(dd.MAX_ONION_FRAMES, int(params["onion_after"])))
                if params.get("stroke_width") is not None:
                    sw = float(params["stroke_width"])
                    if not math.isfinite(sw):
                        return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "stroke_width must be finite.", field="stroke_width")
                    target_a["stroke_width"] = max(dd.MIN_STROKE_WIDTH, min(dd.MAX_STROKE_WIDTH, sw))
                if params.get("color_rgba") is not None:
                    raw_col = params["color_rgba"]
                    if not (isinstance(raw_col, (list, tuple)) and len(raw_col) == 4):
                        return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "color_rgba must have 4 components.", field="color_rgba")
                    col = [float(c) for c in raw_col]
                    if not all(math.isfinite(c) for c in col):
                        return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "color_rgba values must be finite.", field="color_rgba")
                    target_a["color_rgba"] = [max(0.0, min(1.0, c)) for c in col]
                _write_doc_journaled(scene, doc, undo_journal=uj)
                return _ok_receipt(
                    op, f"Updated annotation '{aid}' on '{clip['label']}'.",
                    details={"annotation": target_a, "annotation_count": len(annots)},
                )
            if aact == "REMOVE":
                aid = str(params.get("annot_id") or "")
                kept = [a for a in annots if a.get("id") != aid]
                if len(kept) == len(annots):
                    return make_error_receipt("motion_ref_deck_ops", "NOT_FOUND", f"Annotation {aid!r} not found.")
                clip["annotations"] = kept
            elif aact == "CLEAR_FRAME":
                tf = (
                    int(params["frame"])
                    if params.get("frame") is not None
                    else int(_clip_summary(clip, scene, bdir)["visible_frame"])
                )
                clip["annotations"] = [a for a in annots if int(a.get("frame", -1)) != tf]
            elif aact == "CLEAR_CLIP":
                clip["annotations"] = []
            _write_doc_journaled(scene, doc, undo_journal=uj)
            return _ok_receipt(
                op, f"Updated annotations ({aact}) on '{clip['label']}'.",
                details={"annotation_count": len(clip["annotations"])},
            )

        if op == "CONTACT_SHEET":
            from . import sheet as sh
            clip = dd.get_clip(board, params.get("clip_id")) if params.get("clip_id") else (board["clips"][0] if board["clips"] else None)
            if clip is None:
                return make_error_receipt("motion_ref_deck_ops", "NOT_FOUND", "No reference clip available for CONTACT_SHEET.")
            res = sh.build_contact_sheet(
                clip,
                requested_frames=params.get("frames") or None,
                columns=params.get("columns", 4),
                tile_size=params.get("tile_size", 256),
                image_name=params.get("image_name") or "Angelo_RefDeck_Sheet",
                output_path=params.get("output_path") or "",
                include_annotations=bool(params.get("include_annotations", True)),
                include_guides=bool(params.get("include_guides", True)),
                blend_dir=bdir,
            )
            return _ok_receipt(
                op,
                f"Built contact sheet '{res['image_name']}' ({res['width']}x{res['height']}, {len(res['frames'])} frames).",
                external_effects=(f"write_file:{res['saved_path']}",) if res.get("saved_path") else (),
                details=res,
            )

        if op == "EXPORT_FRAMES":
            from . import sheet as sh
            out_path = str(params.get("output_path") or "").strip()
            if not out_path:
                return make_error_receipt("motion_ref_deck_ops", "VALIDATION", "EXPORT_FRAMES requires output_path.", field="output_path")
            clip = dd.get_clip(board, params.get("clip_id")) if params.get("clip_id") else (board["clips"][0] if board["clips"] else None)
            if clip is None:
                return make_error_receipt("motion_ref_deck_ops", "NOT_FOUND", "No reference clip available for EXPORT_FRAMES.")
            res = sh.export_clip_frames(
                clip, out_path,
                requested_frames=params.get("frames") or None,
                tile_size=params.get("tile_size", 512),
                include_annotations=bool(params.get("include_annotations", True)),
                include_guides=bool(params.get("include_guides", True)),
                blend_dir=bdir,
            )
            return _ok_receipt(
                op,
                f"Exported {len(res['files'])} reference frames to {res['output_dir']}.",
                external_effects=(f"write_dir:{res['output_dir']}",),
                details=res,
            )

        return make_error_receipt("motion_ref_deck_ops", "UNSUPPORTED_OP", f"Unknown operation {op!r}", field="operation")
    except RefusalError as exc:
        return make_error_receipt("motion_ref_deck_ops", exc.code or "REFUSED", str(exc))
    except (ValueError, FileNotFoundError, OSError) as exc:
        return make_error_receipt("motion_ref_deck_ops", "VALIDATION", str(exc))


__all__ = ("apply_motion_ref_deck_ops",)
