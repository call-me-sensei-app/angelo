# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Full render path planning, scene fingerprinting, and duplicate-render detection (split from ``project_folder``).

Pure Python (no bpy at import time) so host tests exercise every branch without Blender.
"""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath

from .job_render_outputs import MAIN_PREFIX
from .job_spec import FORMATS, JobRequestError, VIDEO_FORMATS
from .job_store import ACTIVE


def render_output_paths(workspace_root, output_relative, facts, *, kind, request=None, writes=None):
    """Resolve full disk paths for intermediate frames and final video for the human approval card.

    Never returned to the model; attached to ``Precondition.shown`` for human review only.
    """
    if not workspace_root or not output_relative:
        return None
    effective = str(writes or output_relative).strip().lstrip("/")
    rel_parts = PurePosixPath(effective).parts
    base = Path(workspace_root).joinpath(*rel_parts)
    result = {"folder": str(base if kind == "RENDER_ANIMATION" else base.parent), "output_path": str(base)}
    outputs = facts.get("outputs") or ()
    video = facts.get("video") if isinstance(facts.get("video"), dict) else None
    req = request or {}

    if kind == "RENDER_ANIMATION":
        main_entry = next((entry for entry in outputs if not entry.get("node")), None)
        if main_entry and main_entry.get("file"):
            result["frames_path"] = str(base / main_entry["file"])
        elif facts.get("plan_main_file"):
            result["frames_path"] = str(base / str(facts["plan_main_file"]))
        else:
            fmt = req.get("format", "PNG")
            ext = FORMATS.get(VIDEO_FORMATS.get(fmt, fmt)) or ".png"
            prefix = req.get("name") or MAIN_PREFIX
            pattern = prefix + ("" if "#" in prefix else "####") + ext
            result["frames_path"] = str(base / pattern)
        if video and video.get("file"):
            result["video_path"] = str(base / video["file"])
        extras = [str(base / entry["file"]) for entry in outputs if entry.get("node") and entry.get("file")]
        if extras:
            result["extra_outputs"] = extras[:12]
    elif kind == "RENDER_STILL":
        if outputs and not base.suffix:
            main_entry = next((entry for entry in outputs if not entry.get("node")), outputs[0])
            result["frames_path"] = str(base / main_entry["file"]) if main_entry.get("file") else str(base)
        else:
            result["frames_path"] = str(base)
    return result


def scene_render_fingerprint(scene, *, blend_path="", still=False):
    """Lightweight fingerprint of live scene state (camera, objects, transforms, materials, world, .blend mtime)
    so editing a scene invalidates duplicate-render matching."""
    if scene is None:
        return ""
    parts = [str(getattr(scene, "name", ""))]
    if still:
        parts.append(f"f={getattr(scene, 'frame_current', 0)}")
    render = getattr(scene, "render", None)
    if render is not None:
        parts.append(f"fps={getattr(render, 'fps', 24)}/{getattr(render, 'fps_base', 1.0)}")
    cam = getattr(scene, "camera", None)
    if cam is not None:
        loc = tuple(round(float(v), 4) for v in getattr(cam, "location", (0, 0, 0)))
        rot = tuple(round(float(v), 4) for v in getattr(cam, "rotation_euler", (0, 0, 0)))
        lens = round(float(getattr(getattr(cam, "data", None), "lens", 0.0) or 0.0), 3)
        parts.append(f"cam={getattr(cam, 'name', '')}:{loc}:{rot}:{lens}")
    world = getattr(scene, "world", None)
    if world is not None:
        parts.append(f"world={getattr(world, 'name', '')}")
    objs = getattr(scene, "objects", None)
    if objs is not None:
        items = list(objs.values()) if isinstance(objs, dict) else list(objs)
        summary = []
        for ob in sorted(items[:256], key=lambda o: str(getattr(o, "name", ""))):
            if getattr(ob, "hide_render", False):
                continue
            loc = tuple(round(float(v), 3) for v in getattr(ob, "location", (0, 0, 0)))
            scl = tuple(round(float(v), 3) for v in getattr(ob, "scale", (1, 1, 1)))
            rot = tuple(round(float(v), 3) for v in getattr(ob, "rotation_euler", (0, 0, 0)))
            mats = tuple(getattr(m, "name", "") for m in (getattr(getattr(ob, "data", None), "materials", None) or ()) if m is not None)
            energy = round(float(getattr(getattr(ob, "data", None), "energy", 0.0) or 0.0), 3) if getattr(ob, "type", "") == "LIGHT" else 0.0
            summary.append((getattr(ob, "name", ""), getattr(ob, "type", ""), loc, rot, scl, mats, energy))
        parts.append(f"objs={len(items)}:{summary}")
    if blend_path:
        try:
            st = os.stat(blend_path)
            parts.append(f"blend={st.st_mtime_ns}:{st.st_size}")
        except OSError:
            pass
    return hashlib.sha256(repr(parts).encode("utf-8")).hexdigest()[:16]


def render_signature(request, facts, workspace_root, *, blend_path="", scene_name="", scene_fingerprint=""):
    """Stable signature of an identical render job (ignores ``queue``, ``minutes``, and ``force_new``)."""
    kind = request.get("kind")
    if kind not in ("RENDER_STILL", "RENDER_ANIMATION"):
        return None
    root_text = str(Path(workspace_root).resolve(strict=False)) if workspace_root else ""
    video_info = facts.get("video") if isinstance(facts.get("video"), dict) else {}
    fps = video_info.get("fps") if video_info else facts.get("fps")
    fp = scene_fingerprint or facts.get("scene_fingerprint") or ""
    payload = {
        "kind": kind,
        "root": root_text,
        "output": str(request.get("output") or "").strip().rstrip("/"),
        "blend": str(blend_path or ""),
        "scene": str(scene_name or ""),
        "frames": facts.get("frames") or [request.get("frame_start"), request.get("frame_end")],
        "frame_step": facts.get("frame_step", 1),
        "fps": fps,
        "resolution": facts.get("resolution") or request.get("resolution"),
        "engine": facts.get("engine"),
        "samples": facts.get("samples", request.get("samples")),
        "format": request.get("format", "PNG"),
        "scene_format": facts.get("format") if isinstance(facts.get("format"), dict) else None,
        "video": bool(facts.get("video")),
        "name": request.get("name"),
        "scene_fp": str(fp),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def find_existing_render(records, signature, *, output_exists=None, published_path=None):
    """Find an already-running or already-finished identical render matching ``signature``."""
    if not signature or not records:
        return None
    items = list(records.values()) if isinstance(records, dict) else list(records)
    for rec in items:
        if not isinstance(rec, dict) or rec.get("status") not in ACTIVE:
            continue
        if (rec.get("detail") or {}).get("render_signature") == signature:
            detail = rec.get("detail") or {}
            return {
                "state": "running",
                "job": rec["id"],
                "status": rec["status"],
                "progress": float(rec.get("progress") or 0.0),
                "frames_done": detail.get("frames_done"),
                "frames_total": detail.get("frames_total"),
                "action": "view_progress",
                "action_label": "View progress",  # i18n: model-facing
            }
    finished = [
        rec for rec in items
        if isinstance(rec, dict)
        and rec.get("status") == "done"
        and (rec.get("detail") or {}).get("render_signature") == signature
    ]
    finished.sort(key=lambda r: float(r.get("ended") or r.get("created") or 0.0), reverse=True)
    for rec in finished:
        exists = True if output_exists is None else bool(output_exists(rec))
        if not exists:
            continue
        out_path = published_path(rec) if callable(published_path) else (rec.get("detail") or {}).get("published_path")
        return {
            "state": "done",
            "job": rec["id"],
            "status": "done",
            "output_path": str(out_path) if out_path else "",
            "action": "open_existing",
            "action_label": "Open existing result",  # i18n: model-facing
        }
    return None


def duplicate_render_error(existing):
    """Build the JobRequestError pausing a duplicate render until the person makes an explicit choice."""
    job_id = existing["job"]
    if existing["state"] == "running":
        pct = int(round(100 * float(existing.get("progress") or 0.0)))
        msg = (
            f"An identical render is already running (job {job_id}, {pct}%). "  # i18n: model-facing
            f"Show the person 'View progress' for job {job_id}, or ask if they explicitly want to start "  # i18n: model-facing
            "another render (pass force_new=true after explicit confirmation)."  # i18n: model-facing
        )
    else:
        msg = (
            f"An identical render has already finished (job {job_id}). "  # i18n: model-facing
            f"Offer 'Open existing result' for job {job_id}, or ask if they explicitly want to render "  # i18n: model-facing
            "another copy (pass force_new=true after explicit confirmation)."  # i18n: model-facing
        )
    return JobRequestError(
        msg,
        code="CHECK_FAILED",
        details={
            "reason": "duplicate_render",
            "existing_job": job_id,
            "existing_state": existing["state"],
            "action": existing["action"],
            "action_label": existing["action_label"],
            **({"progress": existing["progress"]} if existing["state"] == "running" else {}),
        },
    )
