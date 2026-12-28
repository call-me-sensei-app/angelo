# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``render_queue_ops`` (Non-Blocking Background Render Queue)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import time
import uuid

from ...studio_command_palette import resolve_project_output_dir
from ...v300_path_guard import require_read_path, require_write_path, safe_filename
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .process import spawn_worker
from .spec import RENDER_QUEUE_SCHEMA
from .state import (
    LOG_FILENAME,
    PAUSE_FLAG_FILENAME,
    PROGRESS_FILENAME,
    TERMINAL_STATES,
    RenderQueueStore,
    atomic_write_json,
    generate_review_sheet_html,
    read_progress_jsonl,
    safe_job_paths,
)

# In-memory live handles keyed by (resolved_queue_root_str, job_id) — never collide across queues!
_ACTIVE_HANDLES = {}
_TIMER_REGISTERED = False


def _queue_active_ids(q_root):
    key_r = str(Path(q_root).resolve())
    return [jid for (r, jid) in _ACTIVE_HANDLES.keys() if r == key_r]


def _default_queue_root(params, *, write=True):
    raw = params.get("queue_dir")
    target = raw if raw else resolve_project_output_dir("Exports/RenderQueue")
    if write:
        return Path(require_write_path(target))
    # Pure read-only containment check (never calls mkdir!)
    return Path(require_write_path(target))


def _ensure_queue_advance_timer(angelo_binary):
    """Lightweight timer polling active workers so Job #2 auto-starts when Job #1 completes."""
    global _TIMER_REGISTERED
    if _TIMER_REGISTERED:
        return
    try:
        import bpy
        timers = getattr(bpy.app, "timers", None)
        if timers is None:
            return

        def _poll_tick():
            global _TIMER_REGISTERED
            if not _ACTIVE_HANDLES:
                _TIMER_REGISTERED = False
                return None
            roots = {r for (r, _jid) in list(_ACTIVE_HANDLES.keys())}
            for r_str in roots:
                try:
                    st = RenderQueueStore(r_str, create=False)
                    _reconcile_active_workers(st, recover_orphans=False)
                    if not _queue_active_ids(r_str) and angelo_binary and Path(angelo_binary).is_file():
                        _launch_next_queued(st, angelo_binary)
                except Exception:
                    pass
            if not _ACTIVE_HANDLES:
                _TIMER_REGISTERED = False
                return None
            return 0.75

        timers.register(_poll_tick, first_interval=0.5)
        _TIMER_REGISTERED = True
    except Exception:
        pass


def _reconcile_active_workers(store, *, recover_orphans=True, read_only=False):
    """Poll live handles for ``store.root`` and optionally transition crashed/orphaned RUNNING jobs to INTERRUPTED."""
    key_r = str(store.root.resolve())
    for (r_str, jid) in list(_ACTIVE_HANDLES.keys()):
        if r_str != key_r:
            continue
        handle = _ACTIVE_HANDLES[(r_str, jid)]
        rc = handle.poll()
        if rc is None:
            # If worker already flushed terminal progress event and is finishing process exit, wait briefly
            try:
                jp_chk = safe_job_paths(store.root, jid)
                ev_chk = (read_progress_jsonl(jp_chk["progress_path"]).get("last_event") or {}).get("event")
                if ev_chk in {"completed", "paused", "error"}:
                    handle.proc.wait(timeout=3.0)
                    rc = handle.poll()
            except Exception:
                pass
        if rc is None:
            continue
        _ACTIVE_HANDLES.pop((r_str, jid), None)
        if read_only:
            continue
        job = store.get_job(jid)
        if job is None or job.get("state") == "CANCELLED":
            continue
        jp = safe_job_paths(store.root, jid)
        prog = read_progress_jsonl(jp["progress_path"])
        last_ev = (prog.get("last_event") or {}).get("event")
        # Check completed BEFORE pause_flag so a finished job with a late pause click is COMPLETED, not PAUSED!
        if rc == 0 and last_ev == "completed":
            store.update_job(jid, state="COMPLETED")
        elif last_ev == "paused" or jp["pause_flag"].is_file():
            store.update_job(jid, state="PAUSED")
        else:
            store.update_job(jid, state="FAILED", exit_code=int(rc))

    # Recover orphaned RUNNING jobs after a foreground restart (no in-memory handle exists)
    if recover_orphans and not read_only and store.state_path.is_file():
        state = store.load()
        live_here = set(_queue_active_ids(store.root))
        changed = False
        for j in state["jobs"]:
            if j.get("state") == "RUNNING" and j.get("job_id") not in live_here:
                ev_o = None
                try:
                    jp_o = safe_job_paths(store.root, j.get("job_id"))
                    ev_o = (read_progress_jsonl(jp_o["progress_path"]).get("last_event") or {}).get("event")
                except ValueError:
                    ev_o = None
                if ev_o == "completed":
                    j["state"] = "COMPLETED"
                elif ev_o == "paused":
                    j["state"] = "PAUSED"
                elif ev_o == "error":
                    j["state"] = "FAILED"
                else:
                    j["state"] = "INTERRUPTED"
                j["updated_at"] = round(time.time(), 3)
                changed = True
        if changed:
            store.save(state)


def _check_dirty_unsaved_images():
    import bpy

    dirty = []
    for img in bpy.data.images:
        if getattr(img, "is_dirty", False):
            dirty.append(img.name)
    return dirty


def _snapshot_current_blend(snap_dir):
    """Save a copy of the active .blend into ``snap_dir/<orig_basename>.blend`` preserving blendcache_<name>."""
    import bpy

    Path(snap_dir).mkdir(parents=True, exist_ok=True)
    cur_fp = getattr(bpy.data, "filepath", "") or ""
    base_name = Path(cur_fp).name if cur_fp else "untitled_scene.blend"
    snap_path = Path(snap_dir) / base_name
    bpy.ops.wm.save_as_mainfile(filepath=str(snap_path), copy=True, relative_remap=True)
    if cur_fp:
        cur_p = Path(cur_fp)
        cache_src = cur_p.parent / f"blendcache_{cur_p.stem}"
        cache_dst = Path(snap_dir) / f"blendcache_{cur_p.stem}"
        if cache_src.is_dir() and not cache_dst.exists():
            try:
                shutil.copytree(cache_src, cache_dst)
            except OSError:
                pass
    return snap_path


def _launch_next_queued(store, angelo_binary):
    """Start the next QUEUED job for ``store.root`` if no worker is currently running for this queue."""
    _reconcile_active_workers(store)
    if _queue_active_ids(store.root):
        return None
    state = store.load()
    nxt = next((j for j in state["jobs"] if j.get("state") == "QUEUED"), None)
    if nxt is None:
        return None
    jid = nxt["job_id"]
    jp = safe_job_paths(store.root, jid)
    jp["job_dir"].mkdir(parents=True, exist_ok=True)
    if jp["pause_flag"].is_file():
        try:
            jp["pause_flag"].unlink()
        except OSError:
            pass
    # Always re-validate blend_path and output_dir containment before spawning!
    blend_fp = require_read_path(nxt["blend_path"], forbid_symlinks=True)
    out_dir = require_write_path(nxt["output_dir"])
    safe_spec = dict(nxt)
    safe_spec["blend_path"] = str(blend_fp)
    safe_spec["output_dir"] = str(out_dir)
    safe_spec["job_dir"] = str(jp["job_dir"])
    safe_spec["progress_path"] = str(jp["progress_path"])
    safe_spec["log_path"] = str(jp["log_path"])
    safe_spec["pause_flag"] = str(jp["pause_flag"])

    worker_script = Path(__file__).resolve().with_name("worker.py")
    atomic_write_json(jp["spec_path"], safe_spec)
    handle = spawn_worker(
        jid,
        angelo_binary,
        blend_fp,
        worker_script,
        jp["spec_path"],
        jp["log_path"],
    )
    _ACTIVE_HANDLES[(str(store.root.resolve()), jid)] = handle
    store.update_job(jid, state="RUNNING")
    _ensure_queue_advance_timer(angelo_binary)
    return jid


def apply_render_queue_ops(context, operation):
    """Execute ``render_queue_ops`` live (STATUS & PREFLIGHT are 100% pure read-only with zero disk writes)."""
    import bpy

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    bad = validate_allowed_keys(p, RENDER_QUEUE_SCHEMA["properties"].keys(), "render_queue_ops")
    if bad is not None:
        return bad
    op = str(p.get("operation") or "STATUS").upper()
    scene = context.scene
    is_ro_op = op in {"STATUS", "PREFLIGHT"} or bool(getattr(context, "is_read_only", False))

    try:
        q_root = _default_queue_root(p, write=not is_ro_op)
    except Exception as err:
        return make_error_receipt("render_queue_ops", "READ_ONLY", str(err), field="queue_dir")
    store = RenderQueueStore(q_root, create=not is_ro_op)

    if op == "STATUS":
        # Strictly read-only: NEVER creates directories, NEVER rewrites queue.json, NEVER writes HTML!
        try:
            summary = store.summarize_jobs() if store.state_path.is_file() else []
        except ValueError as err:
            return make_error_receipt("render_queue_ops", "VALIDATION", str(err), field="queue_dir")
        # Reflect live handle exits in memory without mutating disk when called read-only
        active_ids = []
        key_r = str(q_root.resolve())
        for (r_str, jid), h in list(_ACTIVE_HANDLES.items()):
            if r_str == key_r and h.poll() is None:
                active_ids.append(jid)
        review_path = q_root / "director_review_sheet.html"
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={
                "queue_dir": str(q_root),
                "active_workers": active_ids,
                "job_count": len(summary),
                "jobs": summary,
                "review_sheet_path": str(review_path) if review_path.is_file() else None,
            },
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "PREFLIGHT":
        dirty_imgs = _check_dirty_unsaved_images()
        binary_ok = bool(getattr(bpy.app, "binary_path", "") and Path(bpy.app.binary_path).is_file())
        has_cam = scene.camera is not None
        issues = []
        if dirty_imgs:
            issues.append({"code": "DIRTY_UNSAVED_IMAGES", "images": dirty_imgs})
        if not binary_ok:
            issues.append({"code": "MISSING_BINARY_PATH"})
        if not has_cam:
            issues.append({"code": "NO_ACTIVE_CAMERA"})
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={
                "ready": len(issues) == 0,
                "binary_path": getattr(bpy.app, "binary_path", ""),
                "dirty_unsaved_images": dirty_imgs,
                "has_active_camera": has_cam,
                "queue_dir": str(q_root),
                "issues": issues,
            },
            warnings=issues,
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    try:
        _reconcile_active_workers(store, recover_orphans=True, read_only=False)
    except ValueError as err:
        return make_error_receipt("render_queue_ops", "VALIDATION", str(err), field="queue_dir")

    if op == "REVIEW_SHEET":
        summary = store.summarize_jobs()
        review_path = q_root / "director_review_sheet.html"
        generate_review_sheet_html(summary, review_path)
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={"review_sheet_path": str(review_path), "job_count": len(summary), "jobs": summary},
            artifacts=[str(review_path)],
            external_effects=[f"write:{review_path}"],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ENQUEUE":
        dirty_imgs = _check_dirty_unsaved_images()
        if dirty_imgs and not bool(p.get("allow_dirty_images", False)):
            return make_error_receipt(
                "render_queue_ops", "VALIDATION",
                f"Unsaved dirty images would not appear in background snapshot: {dirty_imgs}. Save images or pass allow_dirty_images=True.",
                field="allow_dirty_images",
            )
        job_inputs = list(p.get("jobs") or [])
        if not job_inputs:
            job_inputs = [{
                "label": f"{scene.name}_{scene.camera.name if scene.camera else 'View'}",
                "scene_name": scene.name,
                "camera_name": scene.camera.name if scene.camera else None,
                "frame_start": int(scene.frame_current),
                "frame_end": int(scene.frame_current),
            }]
        created_jobs = []
        base_out = Path(require_write_path(p["output_dir"])) if p.get("output_dir") else (q_root / "renders")
        # Share ONE snapshot per ENQUEUE batch for jobs without an explicit external blend_path!
        shared_snap = None
        for idx, spec_in in enumerate(job_inputs):
            jid = f"rq_{int(time.time())}_{uuid.uuid4().hex[:6]}"
            jp = safe_job_paths(q_root, jid)
            jp["job_dir"].mkdir(parents=True, exist_ok=True)
            is_external = bool(spec_in.get("blend_path"))
            if is_external:
                blend_fp = Path(require_read_path(spec_in["blend_path"], forbid_symlinks=True))
            else:
                if shared_snap is None:
                    snap_dir = q_root / "snapshots" / f"snap_{int(time.time())}_{uuid.uuid4().hex[:6]}"
                    shared_snap = _snapshot_current_blend(snap_dir)
                blend_fp = shared_snap
            raw_label = str(spec_in.get("label") or f"Job_{idx + 1:02d}")
            # Always isolate each job into its own subfolder so shared output_dirs NEVER collide/skip frames!
            job_out_base = Path(require_write_path(spec_in["output_dir"])) if spec_in.get("output_dir") else base_out
            out_dir = job_out_base / safe_filename(f"{jid}_{raw_label}")
            out_dir.mkdir(parents=True, exist_ok=True)
            if is_external:
                f0 = int(spec_in["frame_start"]) if spec_in.get("frame_start") is not None else None
                f1 = int(spec_in["frame_end"]) if spec_in.get("frame_end") is not None else f0
                scn_nm = spec_in.get("scene_name")
                cam_nm = spec_in.get("camera_name")
            else:
                f0 = int(spec_in["frame_start"]) if spec_in.get("frame_start") is not None else int(scene.frame_current)
                f1 = int(spec_in["frame_end"]) if spec_in.get("frame_end") is not None else f0
                scn_nm = spec_in.get("scene_name") or scene.name
                cam_nm = spec_in.get("camera_name") or (scene.camera.name if scene.camera else None)
            if f0 is not None and f1 is not None and f1 < f0:
                f0, f1 = f1, f0
            ov = dict(spec_in.get("overrides") or {})
            if "keep_viewport_smooth" not in ov:
                ov["keep_viewport_smooth"] = bool(p.get("keep_viewport_smooth", True))
            rec = {
                "job_id": jid,
                "label": raw_label,
                "state": "QUEUED",
                "blend_path": str(blend_fp),
                "snapshot_owned": not is_external,
                "scene_name": scn_nm,
                "camera_name": cam_nm,
                "take_name": spec_in.get("take_name"),
                "frame_start": f0,
                "frame_end": f1,
                "frame_step": max(1, int(spec_in.get("frame_step", 1))),
                "overrides": ov,
                "job_dir": str(jp["job_dir"]),
                "output_dir": str(out_dir),
                "progress_path": str(jp["progress_path"]),
                "log_path": str(jp["log_path"]),
                "pause_flag": str(jp["pause_flag"]),
                "created_at": round(time.time(), 3),
            }
            store.add_job(rec)
            created_jobs.append(rec)
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={"enqueued": [j["job_id"] for j in created_jobs], "jobs": store.summarize_jobs(), "queue_dir": str(q_root)},
            external_effects=[f"snapshot_job:{j['job_id']}" for j in created_jobs],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "START":
        exe = getattr(bpy.app, "binary_path", "")
        if not exe or not Path(exe).is_file():
            return make_error_receipt("render_queue_ops", "VALIDATION", "bpy.app.binary_path is unavailable; cannot launch background Angelo worker")
        started_id = _launch_next_queued(store, exe)
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={"started_job_id": started_id, "jobs": store.summarize_jobs(), "queue_dir": str(q_root)},
            external_effects=[f"spawn_worker:{started_id}"] if started_id else [],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "PAUSE":
        active_here = _queue_active_ids(q_root)
        jid = p.get("job_id") or (active_here[0] if active_here else None)
        job = store.get_job(jid) if jid else None
        if job is None:
            return make_error_receipt("render_queue_ops", "NOT_FOUND", "No running or specified render job to pause", field="job_id")
        if job.get("state") in TERMINAL_STATES:
            return make_error_receipt("render_queue_ops", "VALIDATION", f"Job {jid!r} is already {job.get('state')} and cannot be paused", field="job_id")
        jp = safe_job_paths(q_root, jid)
        jp["job_dir"].mkdir(parents=True, exist_ok=True)
        jp["pause_flag"].write_text("pause\n", encoding="utf-8")
        if jid not in active_here and job.get("state") == "QUEUED":
            store.update_job(jid, state="PAUSED")
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={"job_id": jid, "pause_requested": True, "jobs": store.summarize_jobs()},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RESUME":
        jid = p.get("job_id")
        state = store.load()
        target = store.get_job(jid) if jid else next((j for j in state["jobs"] if j.get("state") in {"PAUSED", "INTERRUPTED"}), None)
        if target is None:
            return make_error_receipt("render_queue_ops", "NOT_FOUND", "No paused or interrupted render job found to resume", field="job_id")
        if target.get("state") not in {"PAUSED", "INTERRUPTED"}:
            return make_error_receipt("render_queue_ops", "VALIDATION", f"Job {target['job_id']!r} is {target.get('state')}, not PAUSED/INTERRUPTED", field="job_id")
        jp = safe_job_paths(q_root, target["job_id"])
        if jp["pause_flag"].is_file():
            jp["pause_flag"].unlink(missing_ok=True)
        store.update_job(target["job_id"], state="QUEUED")
        started_id = None
        exe = getattr(bpy.app, "binary_path", "")
        if exe and Path(exe).is_file():
            started_id = _launch_next_queued(store, exe)
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={"resumed_job_id": target["job_id"], "started_job_id": started_id, "jobs": store.summarize_jobs()},
            external_effects=[f"spawn_worker:{started_id}"] if started_id else [],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CANCEL":
        active_here = _queue_active_ids(q_root)
        jid = p.get("job_id") or (active_here[0] if active_here else None)
        job = store.get_job(jid) if jid else None
        if job is None:
            return make_error_receipt("render_queue_ops", "NOT_FOUND", "No matching render job to cancel", field="job_id")
        if job.get("state") in TERMINAL_STATES:
            return make_error_receipt("render_queue_ops", "VALIDATION", f"Job {jid!r} is already {job.get('state')} and cannot be cancelled", field="job_id")
        store.update_job(jid, state="CANCELLED")
        handle = _ACTIVE_HANDLES.pop((str(q_root.resolve()), jid), None)
        terminated = handle.terminate_group() if handle is not None else False
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={"cancelled_job_id": jid, "process_terminated": terminated, "jobs": store.summarize_jobs()},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "REORDER":
        order = store.reorder(list(p.get("job_ids") or []))
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={"job_order": order, "jobs": store.summarize_jobs()},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CLEAR_DONE":
        # Generate Review Sheet BEFORE removing finished jobs so the HTML gallery preserves completed results!
        before_summary = store.summarize_jobs()
        review_path = q_root / "director_review_sheet.html"
        if bool(p.get("generate_review_sheet", True)) and before_summary:
            generate_review_sheet_html(before_summary, review_path)
        state_before = store.load()
        kept_snaps = {j.get("blend_path") for j in state_before["jobs"] if j.get("state") not in TERMINAL_STATES}
        removed_snaps = {
            j.get("blend_path") for j in state_before["jobs"]
            if j.get("state") in TERMINAL_STATES and j.get("snapshot_owned")
        } - kept_snaps
        removed = store.clear_done()
        # Clean up obsolete owned snapshots no longer referenced by any remaining job
        snaps_root = (q_root / "snapshots").resolve()
        for sp in removed_snaps:
            if not sp:
                continue
            try:
                sp_dir = Path(sp).resolve().parent
                sp_dir.relative_to(snaps_root)
                if sp_dir.is_dir():
                    shutil.rmtree(sp_dir, ignore_errors=True)
            except Exception:
                pass
        return make_measured_receipt(
            "render_queue_ops", op,
            measured={
                "cleared_count": removed,
                "jobs": store.summarize_jobs(),
                "review_sheet_path": str(review_path) if review_path.is_file() else None,
            },
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("render_queue_ops", "UNSUPPORTED_OP", f"Unknown render_queue_ops op: {op}", field="operation")
