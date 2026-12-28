# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``storyboard_previs_ops`` (single-source shot list, markers & 5.x VSE strips)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import time

from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from ...v300_path_guard import require_write_path
from .spec import STORYBOARD_PREVIS_SCHEMA

_ALLOWED_KEYS = frozenset(STORYBOARD_PREVIS_SCHEMA["properties"].keys())
_SHOTS_PROP = "angelo_storyboard_shots_v1"
_MARKERS_PROP = "angelo_storyboard_markers_v1"
_SHOT_NUM_RE = re.compile(r"(\d+)$")


def _load_shots(scene):
    raw = scene.get(_SHOTS_PROP) if scene is not None else None
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def _save_shots(scene, shots):
    scene[_SHOTS_PROP] = json.dumps(shots, sort_keys=True)


def _next_shot_number(shots):
    max_num = 0
    for s in shots:
        m = _SHOT_NUM_RE.search(str(s.get("shot_id") or ""))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return ((max_num // 10) + 1) * 10 if max_num >= 10 else max(10, (len(shots) + 1) * 10)


def _vse_strips_collection(seq_ed):
    """Blender 5.x uses ``sequence_editor.strips`` (fallback to ``sequences`` on older stubs)."""
    return getattr(seq_ed, "strips", None) if hasattr(seq_ed, "strips") else getattr(seq_ed, "sequences", None)


def apply_storyboard_previs_ops(context, operation):
    """Execute ``storyboard_previs_ops`` live."""
    import bpy
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "storyboard_previs_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    if scene is None:
        return make_error_receipt("storyboard_previs_ops", "VALIDATION", "No active scene")

    dry_run = bool(p.get("dry_run", False))
    receipt_mode = str(p.get("receipt") or "SUMMARY").upper()
    fps = int(p.get("fps") or scene.render.fps or 24)
    fps_base = float(p.get("fps_base") or scene.render.fps_base or 1.0)
    origin_frame = max(1, int(getattr(scene, "frame_start", 1) or 1))
    shots = _load_shots(scene)

    if op in {"INSPECT", "DIAGNOSE"}:
        tl = solver.compute_shot_timeline(shots, fps=fps, fps_base=fps_base, start_frame=origin_frame)
        unbound = []
        mismatches = []
        marker_map = {mk.name: int(mk.frame) for mk in getattr(scene, "timeline_markers", ())}
        marker_drift = []
        for sh in tl["shots"]:
            cname = sh.get("camera_name")
            if not cname:
                unbound.append(sh["shot_id"])
            else:
                cam = bpy.data.objects.get(cname)
                if cam is None or cam.type != "CAMERA":
                    mismatches.append({"shot_id": sh["shot_id"], "camera": cname, "reason": "MISSING_CAMERA"})
            if sh["shot_id"] in marker_map and marker_map[sh["shot_id"]] != int(sh["frame_start"]):
                marker_drift.append({"shot_id": sh["shot_id"], "expected_frame": int(sh["frame_start"]), "marker_frame": marker_map[sh["shot_id"]]})
        warnings = []
        if unbound:
            warnings.append({"code": "SB_UNBOUND_SHOTS", "severity": "warn", "msg": f"Unbound shots: {unbound}"})
        if mismatches:
            warnings.append({"code": "SB_CAMERA_MISMATCH", "severity": "warn", "msg": f"{len(mismatches)} shot camera(s) missing."})
        if marker_drift:
            warnings.append({"code": "SB_MARKER_DRIFT", "severity": "warn", "msg": f"{len(marker_drift)} timeline marker(s) drifted from shot start frames."})
        shot_list = tl["shots"] if receipt_mode == "FULL" else tl["shots"][:16]
        return make_measured_receipt(
            "storyboard_previs_ops", op,
            measured={
                "shot_count": len(tl["shots"]),
                "fps": tl["fps"],
                "drop_frame": tl["drop_frame"],
                "start_frame": origin_frame,
                "total_frames": tl["total_frames"],
                "end_tc": tl["end_tc"],
                "unbound": unbound,
                "camera_mismatches": mismatches,
                "marker_drift": marker_drift,
                "shots": shot_list,
                "shots_total": len(tl["shots"]),
                "truncated": len(shot_list) < len(tl["shots"]),
            },
            warnings=warnings,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SHOT":
        act = str(p.get("shot_action", "ADD")).upper()
        next_num = _next_shot_number(shots)
        sid = str(p.get("shot_id") or f"SH_{next_num:03d}")
        if act == "ADD":
            if any(s["shot_id"] == sid for s in shots):
                return make_error_receipt("storyboard_previs_ops", "VALIDATION", f"Shot '{sid}' already exists.", field="shot_id")
            dur = int(p["duration_frames"]) if p.get("duration_frames") is not None else 48
            lens_explicit = p.get("lens_mm") is not None
            lens = float(p["lens_mm"]) if lens_explicit else 35.0
            shots.append({
                "shot_id": sid,
                "title": str(p.get("title") or f"Shot {next_num:03d}"),
                "duration_frames": max(1, dur),
                "camera_name": p.get("camera_name") or f"Cam_{sid}",
                "lens_mm": lens,
                "lens_explicit": lens_explicit,
                "notes": str(p.get("notes") or ""),
            })
        elif act == "EDIT":
            entry = next((s for s in shots if s["shot_id"] == sid), None)
            if entry is None:
                return make_error_receipt("storyboard_previs_ops", "NOT_FOUND", f"Shot '{sid}' not found.", field="shot_id")
            for k in ("title", "duration_frames", "camera_name", "lens_mm", "notes"):
                if p.get(k) is not None:
                    entry[k] = p[k]
                    if k == "lens_mm":
                        entry["lens_explicit"] = True
        elif act == "REORDER":
            idx = next((i for i, s in enumerate(shots) if s["shot_id"] == sid), None)
            if idx is None:
                return make_error_receipt("storyboard_previs_ops", "NOT_FOUND", f"Shot '{sid}' not found.", field="shot_id")
            item = shots.pop(idx)
            raw_ni = p.get("new_index")
            new_i = max(0, min(len(shots), int(raw_ni) if raw_ni is not None else 0))
            shots.insert(new_i, item)
        elif act == "REMOVE":
            before = len(shots)
            shots = [s for s in shots if s["shot_id"] != sid]
            if len(shots) == before:
                return make_error_receipt("storyboard_previs_ops", "NOT_FOUND", f"Shot '{sid}' not found.", field="shot_id")
        if not dry_run:
            _save_shots(scene, shots)
        tl = solver.compute_shot_timeline(shots, fps=fps, fps_base=fps_base, start_frame=origin_frame)
        return make_measured_receipt(
            "storyboard_previs_ops", op,
            measured={"dry_run": dry_run, "shot_id": sid, "shot_count": len(shots), "fps": tl["fps"], "end_tc": tl["end_tc"]},
            changed=[scene.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BIND_CAMERAS":
        if not shots:
            return make_error_receipt("storyboard_previs_ops", "VALIDATION", "Shot list is empty; add shots first.")
        tl = solver.compute_shot_timeline(shots, fps=fps, fps_base=fps_base, start_frame=origin_frame)
        created_cams = []
        bound = 0
        if not dry_run:
            scene.render.fps = fps
            scene.render.fps_base = fps_base
            # Remove ONLY markers previously owned by Angelo (never arbitrary user 'SH_*' markers!)
            prev_owned = set()
            raw_mk = scene.get(_MARKERS_PROP)
            if isinstance(raw_mk, str) and raw_mk.strip():
                try:
                    prev_owned = set(json.loads(raw_mk))
                except Exception:
                    prev_owned = set()
            owned_targets = prev_owned | {s["shot_id"] for s in tl["shots"]}
            for mk in list(scene.timeline_markers):
                if mk.name in owned_targets:
                    scene.timeline_markers.remove(mk)
            new_owned = []
            for idx, (raw_sh, sh) in enumerate(zip(shots, tl["shots"])):
                cname = sh.get("camera_name") or f"Cam_{sh['shot_id']}"
                cam = bpy.data.objects.get(cname)
                created_now = False
                if (cam is None or cam.type != "CAMERA") and bool(p.get("create_missing_cameras", True)):
                    cdata = bpy.data.cameras.new(cname)
                    cdata.lens = float(sh["lens_mm"])
                    cam = bpy.data.objects.new(cname, cdata)
                    cam.location = (idx * 3.0, -6.0, 1.7)
                    cam.rotation_euler = (1.48, 0.0, 0.0)
                    scene.collection.objects.link(cam)
                    created_cams.append(cam.name)
                    created_now = True
                    # Persist actual Blender-assigned camera name if collision added '.001'
                    raw_sh["camera_name"] = cam.name
                if cam is not None and cam.type == "CAMERA":
                    if created_now or bool(raw_sh.get("lens_explicit", False)):
                        cam.data.lens = float(sh["lens_mm"])
                    mk = scene.timeline_markers.new(sh["shot_id"], frame=int(sh["frame_start"]))
                    mk.camera = cam
                    new_owned.append(mk.name)
                    if idx == 0 and scene.camera is None:
                        scene.camera = cam
                    bound += 1
            _save_shots(scene, shots)
            scene[_MARKERS_PROP] = json.dumps(new_owned)
            scene.frame_start = origin_frame
            scene.frame_end = max(origin_frame, origin_frame + tl["total_frames"] - 1)
        return make_measured_receipt(
            "storyboard_previs_ops", op,
            measured={
                "dry_run": dry_run,
                "bound_shots": bound if not dry_run else len(tl["shots"]),
                "created_cameras": created_cams,
                "fps": tl["fps"],
                "start_frame": origin_frame,
                "end_tc": tl["end_tc"],
            },
            changed=created_cams + ([scene.name] if not dry_run else []),
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ASSEMBLE_TIMELINE":
        if not shots:
            return make_error_receipt("storyboard_previs_ops", "VALIDATION", "Shot list is empty; add shots first.")
        tl = solver.compute_shot_timeline(shots, fps=fps, fps_base=fps_base, start_frame=origin_frame)
        edit_scene_name = f"{scene.name}_Edit"
        strips_built = 0
        strip_info = []
        if not dry_run:
            # Dedicated EDIT scene so Scene strips never reference their own scene!
            edit_sc = bpy.data.scenes.get(edit_scene_name) or bpy.data.scenes.new(edit_scene_name)
            edit_sc.render.fps = fps
            edit_sc.render.fps_base = fps_base
            edit_sc.render.resolution_x = scene.render.resolution_x
            edit_sc.render.resolution_y = scene.render.resolution_y
            edit_sc.render.resolution_percentage = scene.render.resolution_percentage
            try:
                edit_sc.view_settings.view_transform = scene.view_settings.view_transform
            except Exception:
                pass
            edit_sc.sequence_editor_create()
            strips = _vse_strips_collection(edit_sc.sequence_editor)
            if strips is not None:
                for st in list(strips):
                    if st.name.startswith("Angelo_Shot_"):
                        strips.remove(st)
                for sh in tl["shots"]:
                    f0 = int(sh["frame_start"])
                    dur = int(sh["duration_frames"])
                    # Align source scene 1:1 at origin_frame, then trim window to [f0, f0 + dur)
                    # so Shot k actually displays source frames f0 .. f0+dur-1 instead of replaying frame 1!
                    strip = strips.new_scene(
                        name=f"Angelo_Shot_{sh['shot_id']}",
                        scene=scene,
                        channel=1,
                        frame_start=origin_frame,
                    )
                    offset_in = max(0, f0 - origin_frame)
                    strip.frame_offset_start = offset_in
                    strip.frame_final_duration = dur
                    cam = bpy.data.objects.get(sh.get("camera_name") or "")
                    if cam is not None and cam.type == "CAMERA" and hasattr(strip, "scene_camera"):
                        strip.scene_camera = cam
                    strips_built += 1
                    strip_info.append({
                        "shot_id": sh["shot_id"],
                        "frame_final_start": int(strip.frame_final_start),
                        "frame_final_end": int(strip.frame_final_end),
                        "frame_offset_start": int(strip.frame_offset_start),
                    })
            edit_sc.frame_start = origin_frame
            edit_sc.frame_end = max(origin_frame, origin_frame + tl["total_frames"] - 1)
        return make_measured_receipt(
            "storyboard_previs_ops", op,
            measured={
                "dry_run": dry_run,
                "edit_scene": edit_scene_name,
                "strips_built": strips_built if not dry_run else len(tl["shots"]),
                "strips": strip_info[:16] if receipt_mode != "FULL" else strip_info,
                "fps": tl["fps"],
                "end_tc": tl["end_tc"],
            },
            changed=[edit_scene_name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CONFIG_BURN_IN":
        r = scene.render
        enabled = bool(p.get("burn_in_enabled", True))
        proj_txt = str(p.get("burn_in_project") or "Angelo Previs").strip()
        note_txt = str(p.get("burn_in_note") or "").strip()
        note = f"{proj_txt} | {note_txt}" if note_txt else proj_txt
        if not dry_run:
            r.use_stamp = enabled
            r.use_stamp_frame = enabled
            r.use_stamp_time = enabled and bool(p.get("show_timecode", True))
            r.use_stamp_camera = enabled and bool(p.get("show_camera", True))
            r.use_stamp_lens = enabled and bool(p.get("show_lens", True))
            r.use_stamp_marker = enabled
            r.use_stamp_date = enabled
            # Explicitly suppress local machine path / render-time leaks in client review deliverables
            for leak_flag in ("use_stamp_filename", "use_stamp_render_time", "use_stamp_memory", "use_stamp_hostname"):
                if hasattr(r, leak_flag):
                    setattr(r, leak_flag, False)
            r.use_stamp_note = enabled and bool(note)
            r.stamp_note_text = note
            r.stamp_font_size = 16
        return make_measured_receipt(
            "storyboard_previs_ops", op,
            measured={"dry_run": dry_run, "burn_in_enabled": enabled, "note": note},
            changed=[scene.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "PLAYBLAST":
        out_raw = p.get("output_path")
        if not out_raw:
            return make_error_receipt("storyboard_previs_ops", "VALIDATION", "PLAYBLAST requires output_path.", field="output_path")
        try:
            out_p = require_write_path(out_raw)
        except Exception as exc:
            return make_error_receipt("storyboard_previs_ops", "PATH_REFUSED", str(exc), field="output_path")
        tl = solver.compute_shot_timeline(shots, fps=fps, fps_base=fps_base, start_frame=origin_frame)
        f_end = max(origin_frame, origin_frame + tl["total_frames"] - 1)
        written_artifacts = []
        render_mode = "DRY_RUN"
        if not dry_run:
            out_p.parent.mkdir(parents=True, exist_ok=True)
            prev_fp = scene.render.filepath
            prev_eng = scene.render.engine
            prev_fmt = scene.render.image_settings.file_format
            prev_cam = scene.camera
            temp_cam = None
            try:
                if scene.camera is None:
                    # Prefer first bound shot camera or create a temporary preview camera
                    first_cam = next(
                        (bpy.data.objects[s["camera_name"]] for s in shots if s.get("camera_name") in bpy.data.objects and bpy.data.objects[s["camera_name"]].type == "CAMERA"),
                        None,
                    )
                    if first_cam is not None:
                        scene.camera = first_cam
                    else:
                        cd = bpy.data.cameras.new("_Angelo_Playblast_Cam")
                        temp_cam = bpy.data.objects.new("_Angelo_Playblast_Cam", cd)
                        temp_cam.location = (0.0, -6.0, 2.0)
                        temp_cam.rotation_euler = (1.35, 0.0, 0.0)
                        scene.collection.objects.link(temp_cam)
                        scene.camera = temp_cam
                scene.render.engine = "BLENDER_WORKBENCH"
                scene.render.image_settings.file_format = "PNG"
                scene.render.filepath = str(out_p)
                scene.frame_set(origin_frame)
                if bool(p.get("render_animation", False)):
                    scene.frame_start = origin_frame
                    scene.frame_end = f_end
                    bpy.ops.render.render(animation=True)
                    render_mode = "WORKBENCH_ANIMATION"
                    written_artifacts = sorted(str(f) for f in out_p.parent.glob(f"{out_p.stem}*.png") if f.is_file())
                else:
                    bpy.ops.render.render(write_still=True)
                    render_mode = "WORKBENCH_STILL"
                    cand = out_p if out_p.is_file() else out_p.with_suffix(".png")
                    if cand.is_file():
                        written_artifacts = [str(cand)]
            except Exception as exc:
                render_mode = f"PREPARED_ONLY ({exc})"
            finally:
                scene.render.filepath = prev_fp
                scene.render.engine = prev_eng
                scene.render.image_settings.file_format = prev_fmt
                scene.camera = prev_cam
                if temp_cam is not None:
                    cd = temp_cam.data
                    bpy.data.objects.remove(temp_cam, do_unlink=True)
                    if cd is not None and cd.users == 0:
                        bpy.data.cameras.remove(cd)
        return make_measured_receipt(
            "storyboard_previs_ops", op,
            measured={
                "dry_run": dry_run,
                "output_path": str(out_p),
                "render_mode": render_mode,
                "rendered_files": len(written_artifacts),
                "frame_range": [origin_frame, f_end],
                "end_tc": tl["end_tc"],
            },
            artifacts=written_artifacts,
            external_effects=[f"write_file:{a}" for a in written_artifacts],
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ATTACH_STROKES":
        gp_obj = bpy.data.objects.get(str(p.get("gp_object") or ""))
        arm = bpy.data.objects.get(str(p.get("armature") or ""))
        bone = str(p.get("bone_name") or "")
        if gp_obj is None or arm is None or arm.type != "ARMATURE":
            return make_error_receipt("storyboard_previs_ops", "VALIDATION", "ATTACH_STROKES requires gp_object and armature.")
        if gp_obj.type not in {"GREASEPENCIL", "GPENCIL"}:
            return make_error_receipt("storyboard_previs_ops", "VALIDATION", f"gp_object '{gp_obj.name}' has type '{gp_obj.type}', expected GREASEPENCIL.", field="gp_object")
        if bone and bone not in arm.data.bones:
            return make_error_receipt("storyboard_previs_ops", "NOT_FOUND", f"Bone '{bone}' not found in '{arm.name}'.", field="bone_name")
        if not dry_run:
            mw = gp_obj.matrix_world.copy()
            gp_obj.parent = arm
            if bone:
                gp_obj.parent_type = "BONE"
                gp_obj.parent_bone = bone
            else:
                gp_obj.parent_type = "OBJECT"
            gp_obj.matrix_world = mw
        return make_measured_receipt(
            "storyboard_previs_ops", op,
            measured={"dry_run": dry_run, "gp_object": gp_obj.name, "armature": arm.name, "bone": bone or None},
            changed=[gp_obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("storyboard_previs_ops", "UNSUPPORTED_OP", f"Unknown storyboard_previs_ops op: {op}", field="operation")


__all__ = ("apply_storyboard_previs_ops",)
