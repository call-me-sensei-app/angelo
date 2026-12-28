# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless ``Angelo -b`` render queue worker: safe overrides, compositor output confinement, cooperative pause & atomic frame swap."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
import time


def _start_parent_eof_watchdog():
    """Exit cleanly if the foreground parent dies and closes stdin (cross-platform crash safety)."""
    def _watch():
        try:
            sys.stdin.read()
        except Exception:
            pass
        os._exit(2)

    t = threading.Thread(target=_watch, daemon=True)
    t.start()


def _append_progress(progress_path, payload):
    line = (json.dumps(payload, sort_keys=True) + "\n").encode("utf-8")
    with open(progress_path, "ab") as fh:
        fh.write(line)
        fh.flush()


def _sanitize_output_item_name(name):
    """Strip any directory traversal or separators from a Compositor File Output slot name."""
    raw = str(name or "output").replace("\\", "/")
    cleaned = raw.split("/")[-1].replace("..", "").strip()
    return cleaned or "output"


def _confine_compositor_file_outputs(scene, confined_dir):
    """Recursively re-root and mute Compositor File Output nodes (top-level AND nested groups; Blender 5.3 ``directory`` & ``base_path``)."""
    import warnings
    roots = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        for attr in ("compositing_node_group", "node_tree"):
            t = getattr(scene, attr, None)
            if t is not None and t not in roots:
                roots.append(t)
    if not roots:
        return 0
    confined = 0
    safe_sub = Path(confined_dir) / "_comp_outputs"
    visited = set()

    def _walk(tree):
        nonlocal confined
        if tree is None:
            return
        tid = id(tree)
        if tid in visited:
            return
        visited.add(tid)
        for node in getattr(tree, "nodes", ()):
            ntype = getattr(node, "type", "")
            if ntype == "OUTPUT_FILE":
                safe_sub.mkdir(parents=True, exist_ok=True)
                # Blender 5.3 renamed base_path -> directory; confine BOTH!
                if hasattr(node, "directory"):
                    node.directory = str(safe_sub)
                if hasattr(node, "base_path"):
                    node.base_path = str(safe_sub)
                for item in getattr(node, "file_output_items", ()):
                    if hasattr(item, "name"):
                        item.name = _sanitize_output_item_name(item.name)
                for slot in getattr(node, "file_slots", ()):
                    if hasattr(slot, "path"):
                        slot.path = _sanitize_output_item_name(slot.path)
                if hasattr(node, "mute"):
                    node.mute = True
                confined += 1
            elif getattr(node, "node_tree", None) is not None:
                _walk(node.node_tree)

    for root_tree in roots:
        _walk(root_tree)
    return confined


def _read_recorded_frames(progress_path):
    """Return set of frame numbers recorded as completed in THIS job's progress log."""
    done = set()
    p = Path(progress_path)
    if not p.is_file():
        return done
    try:
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("event") == "frame_done" and "frame" in rec:
                    done.add(int(rec["frame"]))
    except OSError:
        pass
    return done


def run_worker(spec_path):
    import bpy

    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    job_id = str(spec["job_id"])
    progress_path = Path(spec["progress_path"])
    pause_flag = Path(spec["pause_flag"])
    out_dir = Path(spec["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    scene_name = spec.get("scene_name")
    scene = bpy.data.scenes.get(scene_name) if scene_name else bpy.context.scene
    if scene is None:
        _append_progress(progress_path, {"event": "error", "job_id": job_id, "message": f"Scene {scene_name!r} not found"})
        return 2

    # Optional Take activation via takes_engine (FATAL if requested take fails to activate!)
    take_name = spec.get("take_name")
    if take_name:
        try:
            from angelo_agent import takes_engine
            takes_engine.activate_take(scene, take_name)
        except Exception as err:
            _append_progress(progress_path, {"event": "error", "job_id": job_id, "message": f"take_activate_failed:{err}"})
            return 2

    # Confine compositor outputs AFTER take activation (in case take switched compositor trees!)
    _confine_compositor_file_outputs(scene, out_dir)

    cam_name = spec.get("camera_name")
    if cam_name:
        cam_obj = scene.objects.get(cam_name)
        if cam_obj is None or cam_obj.type != "CAMERA":
            _append_progress(progress_path, {"event": "error", "job_id": job_id, "message": f"Camera {cam_name!r} not found"})
            return 2
        scene.camera = cam_obj

    ov = spec.get("overrides") or {}
    eng = str(ov.get("engine") or "KEEP").upper()
    if eng != "KEEP":
        for cand in (eng, "BLENDER_EEVEE_NEXT" if eng == "BLENDER_EEVEE" else eng):
            try:
                scene.render.engine = cand
                break
            except TypeError:
                pass
    if ov.get("resolution_x"):
        scene.render.resolution_x = int(ov["resolution_x"])
    if ov.get("resolution_y"):
        scene.render.resolution_y = int(ov["resolution_y"])
    if ov.get("samples"):
        samp = max(1, int(ov["samples"]))
        if scene.render.engine == "CYCLES" and hasattr(scene, "cycles"):
            scene.cycles.samples = samp
        elif hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = samp

    # Keep viewport smooth mode: throttle to CPU + (N - 2) threads to avoid saturating the single GPU
    if bool(ov.get("keep_viewport_smooth", True)):
        if scene.render.engine == "CYCLES" and hasattr(scene, "cycles"):
            scene.cycles.device = "CPU"
        n_cpu = os.cpu_count() or 4
        scene.render.threads_mode = "FIXED"
        scene.render.threads = max(1, n_cpu - 2)

    # Blender 5.x safe image output format setup (sets media_type="IMAGE" first; respects EXR when KEEP/OPEN_EXR)
    img_set = scene.render.image_settings
    req_fmt = str(ov.get("output_format") or "KEEP").upper()
    cur_fmt = str(getattr(img_set, "file_format", "PNG")).upper()
    if req_fmt == "OPEN_EXR" or (req_fmt == "KEEP" and cur_fmt in {"OPEN_EXR", "OPEN_EXR_MULTILAYER"}):
        if hasattr(img_set, "media_type"):
            img_set.media_type = "MULTI_LAYER_IMAGE" if cur_fmt == "OPEN_EXR_MULTILAYER" else "IMAGE"
        img_set.file_format = cur_fmt if cur_fmt in {"OPEN_EXR", "OPEN_EXR_MULTILAYER"} else "OPEN_EXR"
        ext = ".exr"
    else:
        if hasattr(img_set, "media_type"):
            img_set.media_type = "IMAGE"
        img_set.file_format = "PNG"
        ext = ".png"
    scene.render.use_file_extension = False

    f0 = int(spec["frame_start"]) if spec.get("frame_start") is not None else int(scene.frame_start)
    f1 = int(spec["frame_end"]) if spec.get("frame_end") is not None else int(scene.frame_end if spec.get("frame_start") is None else f0)
    step = max(1, int(spec.get("frame_step", 1)))
    frames = list(range(f0, f1 + 1, step))
    recorded_done = _read_recorded_frames(progress_path)

    _append_progress(progress_path, {"event": "started", "job_id": job_id, "frames_total": len(frames), "ts": round(time.time(), 3)})

    for fr in frames:
        if pause_flag.is_file():
            _append_progress(progress_path, {"event": "paused", "job_id": job_id, "next_frame": fr, "ts": round(time.time(), 3)})
            return 0
        final_img = out_dir / f"frame_{fr:04d}{ext}"
        if fr in recorded_done and final_img.is_file() and final_img.stat().st_size > 0:
            _append_progress(progress_path, {"event": "frame_done", "job_id": job_id, "frame": fr, "elapsed_s": 0.0, "skipped": True, "image_path": str(final_img)})
            continue
        part_img = out_dir / f".frame_{fr:04d}.part{ext}"
        t0 = time.perf_counter()
        scene.frame_set(fr)
        scene.render.filepath = str(part_img)
        bpy.ops.render.render(write_still=True, scene=scene.name)
        if not part_img.is_file() or part_img.stat().st_size <= 0:
            _append_progress(progress_path, {"event": "error", "job_id": job_id, "frame": fr, "message": f"Render produced no output file at {part_img}"})
            return 3
        os.replace(part_img, final_img)
        dt = time.perf_counter() - t0
        _append_progress(progress_path, {
            "event": "frame_done",
            "job_id": job_id,
            "frame": fr,
            "elapsed_s": round(dt, 3),
            "image_path": str(final_img),
            "ts": round(time.time(), 3),
        })

    _append_progress(progress_path, {"event": "completed", "job_id": job_id, "ts": round(time.time(), 3)})
    return 0


if __name__ == "__main__":
    _start_parent_eof_watchdog()
    argv = sys.argv
    if "--" in argv:
        idx = argv.index("--")
        if idx + 1 < len(argv):
            sys.exit(run_worker(argv[idx + 1]))
    sys.exit(1)
