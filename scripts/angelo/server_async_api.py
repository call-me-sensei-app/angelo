# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Async Job Queue, SSE Progress Streaming, Live /v1/geonodes-recook, /v1/openapi.json & /v1/catalog for angelo-server."""

from concurrent.futures import ThreadPoolExecutor
import json
import math
import threading
import time
import uuid


class AsyncJobOverloadError(RuntimeError):
    """Raised when async job queue reaches its bounded capacity."""


class AsyncJobManager:
    """Thread-safe bounded async job queue dispatching non-blocking jobs onto ServerWorkerPool."""

    def __init__(self, pool, max_jobs=256, max_workers=8, max_pending=64):
        self._pool = pool
        self._max_jobs = int(max_jobs)
        self._max_pending = int(max_pending)
        pool_workers = getattr(pool, "num_workers", None)
        eff_workers = max(1, int(max_workers))
        if isinstance(pool_workers, int) and not isinstance(pool_workers, bool) and pool_workers >= 1:
            self._max_running = min(eff_workers, pool_workers)
        else:
            self._max_running = eff_workers
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._jobs = {}
        self._in_flight = 0
        self._running_count = 0
        self._closed = False
        self._executor = ThreadPoolExecutor(max_workers=eff_workers, thread_name_prefix="angelo-job")

    def close(self):
        with self._cond:
            if self._closed:
                return
            self._closed = True
            self._cond.notify_all()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _snapshot_locked(self, rec):
        return {
            "ok": True,
            "job_id": rec["job_id"],
            "op": rec["op"],
            "status": rec["status"],
            "stage": rec["stage"],
            "step": rec["step"],
            "step_index": rec["step_index"],
            "step_total": rec["step_total"],
            "progress": rec["progress"],
            "cancel_requested": rec["cancel_requested"],
            "cancelled_at": rec["cancelled_at"],
            "created_at": rec["created_at"],
            "updated_at": rec["updated_at"],
            "result": rec["result"],
            "error": rec["error"],
            "error_code": rec.get("error_code"),
            "events": list(rec["events"]),
        }

    def _finish_in_flight_locked(self, rec):
        if rec.get("counted"):
            rec["counted"] = False
            self._in_flight = max(0, self._in_flight - 1)

    def report_progress(self, jid, step, *, step_index=None, step_total=None, progress=None):
        """Record an explicit step-level progress update for an active job."""
        now = time.time()
        with self._lock:
            rec = self._jobs.get(jid)
            if rec is None or rec["done_ev"].is_set():
                return None
            if step_total is not None and int(step_total) > 0:
                rec["step_total"] = int(step_total)
            if step_index is not None:
                rec["step_index"] = max(0, min(rec["step_total"], int(step_index)))
            rec["step"] = str(step or rec["step"])
            if progress is not None:
                rec["progress"] = round(max(0.0, min(1.0, float(progress))), 4)
            elif rec["step_total"] > 0:
                rec["progress"] = round(max(0.0, min(0.99, float(rec["step_index"]) / float(rec["step_total"]))), 4)
            rec["updated_at"] = now
            rec["events"].append({
                "stage": rec["stage"], "status": rec["status"], "step": rec["step"],
                "step_index": rec["step_index"], "step_total": rec["step_total"],
                "progress": rec["progress"], "ts": now,
            })
            return self._snapshot_locked(rec)

    def cancel_job(self, jid):
        """Cancel a queued or running async job cleanly; returns updated snapshot or None if unknown."""
        now = time.time()
        with self._cond:
            rec = self._jobs.get(jid)
            if rec is None:
                return None
            if rec["status"] in {"succeeded", "failed", "cancelled"}:
                return self._snapshot_locked(rec)
            rec["cancel_requested"] = True
            rec["cancelled_at"] = rec["cancelled_at"] or now
            rec["updated_at"] = now
            if rec["status"] == "queued":
                rec["status"] = "cancelled"
                rec["stage"] = "cancelled"
                rec["step"] = "cancelled"
                rec["error"] = "Cancelled by client"
                rec["error_code"] = "CANCELLED"
                rec["events"].append({
                    "stage": "cancelled", "status": "cancelled", "step": "cancelled",
                    "step_index": rec["step_index"], "step_total": rec["step_total"],
                    "progress": rec["progress"], "ts": now,
                })
                fut = rec.get("future")
                if fut is not None:
                    fut.cancel()
                self._finish_in_flight_locked(rec)
                rec["done_ev"].set()
                self._cond.notify_all()
            elif rec["status"] == "running":
                rec["status"] = "cancelling"
                rec["stage"] = "cancelling"
                rec["step"] = "cancelling"
                rec["events"].append({
                    "stage": "cancelling", "status": "cancelling", "step": "cancelling",
                    "step_index": rec["step_index"], "step_total": rec["step_total"],
                    "progress": rec["progress"], "ts": now,
                })
                self._cond.notify_all()
            return self._snapshot_locked(rec)

    def submit(self, op, payload, timeout=None, cleanup_job_dir=False):
        jid = uuid.uuid4().hex[:16]
        now = time.time()
        ops_list = ((payload or {}).get("program") or {}).get("operations") if isinstance(payload, dict) else None
        step_total = max(3, len(ops_list) + 2) if isinstance(ops_list, list) and ops_list else 3
        rec = {
            "job_id": jid,
            "op": op,
            "status": "queued",
            "stage": "queued",
            "step": "queued",
            "step_index": 0,
            "step_total": step_total,
            "progress": 0.0,
            "cancel_requested": False,
            "cancelled_at": None,
            "created_at": now,
            "updated_at": now,
            "result": None,
            "error": None,
            "error_code": None,
            "counted": True,
            "future": None,
            "events": [{
                "stage": "queued", "status": "queued", "step": "queued",
                "step_index": 0, "step_total": step_total, "progress": 0.0, "ts": now,
            }],
            "done_ev": threading.Event(),
        }
        with self._lock:
            if self._closed:
                raise AsyncJobOverloadError("Async job manager is shut down")
            if self._in_flight >= self._max_pending:
                raise AsyncJobOverloadError("Async job queue is at capacity; retry later")
            while len(self._jobs) >= self._max_jobs:
                evict = next((k for k, v in self._jobs.items() if v["done_ev"].is_set()), None)
                if evict is None:
                    raise AsyncJobOverloadError("All retained job slots are active; retry later")
                self._jobs.pop(evict, None)
            self._jobs[jid] = rec
            self._in_flight += 1
            snap = self._snapshot_locked(rec)

        def _worker():
            acquired_slot = False
            with self._cond:
                while not self._closed and not rec["cancel_requested"] and self._running_count >= self._max_running:
                    self._cond.wait(timeout=0.05)
                if rec["cancel_requested"] or self._closed:
                    now_c = time.time()
                    if rec["status"] != "cancelled":
                        rec["status"] = "cancelled"
                        rec["stage"] = "cancelled"
                        rec["step"] = "cancelled"
                        rec["updated_at"] = now_c
                        rec["cancelled_at"] = rec["cancelled_at"] or now_c
                        rec["error"] = "Cancelled by client" if rec["cancel_requested"] else "Async job manager shut down"
                        rec["error_code"] = "CANCELLED"
                        rec["events"].append({
                            "stage": "cancelled", "status": "cancelled", "step": "cancelled",
                            "step_index": rec["step_index"], "step_total": rec["step_total"],
                            "progress": rec["progress"], "ts": now_c,
                        })
                    self._finish_in_flight_locked(rec)
                    rec["done_ev"].set()
                    return
                self._running_count += 1
                acquired_slot = True
                t_start = time.time()
                rec["status"] = "running"
                rec["stage"] = "running"
                rec["step"] = "executing"
                rec["step_index"] = 1
                rec["progress"] = round(1.0 / float(rec["step_total"]), 4)
                rec["updated_at"] = t_start
                rec["events"].append({
                    "stage": "running", "status": "running", "step": "executing",
                    "step_index": rec["step_index"], "step_total": rec["step_total"],
                    "progress": rec["progress"], "ts": t_start,
                })
            try:
                out = self._pool.submit(op, payload, timeout=timeout, cleanup_job_dir=cleanup_job_dir)
                t_end = time.time()
                with self._cond:
                    if rec["cancel_requested"]:
                        rec["status"] = "cancelled"
                        rec["stage"] = "cancelled"
                        rec["step"] = "cancelled"
                        rec["updated_at"] = t_end
                        rec["error"] = "Cancelled by client"
                        rec["error_code"] = "CANCELLED"
                        rec["events"].append({
                            "stage": "cancelled", "status": "cancelled", "step": "cancelled",
                            "step_index": rec["step_index"], "step_total": rec["step_total"],
                            "progress": rec["progress"], "ts": t_end,
                        })
                    else:
                        rec["status"] = "succeeded" if out.get("ok") else "failed"
                        rec["stage"] = rec["status"]
                        rec["step"] = "completed" if out.get("ok") else "failed"
                        rec["step_index"] = rec["step_total"]
                        rec["progress"] = 1.0
                        rec["updated_at"] = t_end
                        rec["result"] = out
                        if not out.get("ok"):
                            rec["error"] = out.get("error", "job failed")
                            rec["error_code"] = out.get("error_code") or rec.get("error_code")
                        rec["events"].append({
                            "stage": rec["stage"], "status": rec["status"], "step": rec["step"],
                            "step_index": rec["step_index"], "step_total": rec["step_total"],
                            "progress": 1.0, "ts": t_end,
                        })
            except Exception as exc:
                t_end = time.time()
                err_code = str(getattr(exc, "code", "") or "INTERNAL_ERROR")
                with self._cond:
                    if rec["cancel_requested"]:
                        rec["status"] = "cancelled"
                        rec["stage"] = "cancelled"
                        rec["step"] = "cancelled"
                        rec["updated_at"] = t_end
                        rec["error"] = "Cancelled by client"
                        rec["error_code"] = "CANCELLED"
                        rec["events"].append({
                            "stage": "cancelled", "status": "cancelled", "step": "cancelled",
                            "step_index": rec["step_index"], "step_total": rec["step_total"],
                            "progress": rec["progress"], "ts": t_end,
                        })
                    else:
                        rec["status"] = "failed"
                        rec["stage"] = "failed"
                        rec["step"] = "failed"
                        rec["step_index"] = rec["step_total"]
                        rec["progress"] = 1.0
                        rec["updated_at"] = t_end
                        rec["error"] = str(exc)
                        rec["error_code"] = err_code
                        rec["events"].append({
                            "stage": "failed", "status": "failed", "step": "failed",
                            "step_index": rec["step_index"], "step_total": rec["step_total"],
                            "progress": 1.0, "error": str(exc), "error_code": err_code, "ts": t_end,
                        })
            finally:
                with self._cond:
                    if acquired_slot:
                        self._running_count = max(0, self._running_count - 1)
                    self._finish_in_flight_locked(rec)
                    rec["done_ev"].set()
                    self._cond.notify_all()

        fut = self._executor.submit(_worker)
        with self._lock:
            rec["future"] = fut
        return snap

    def snapshot(self, jid, *, wait_seconds=0.0):
        wait_s = max(0.0, min(55.0, float(wait_seconds or 0.0)))
        with self._lock:
            rec = self._jobs.get(jid)
            if rec is None:
                return None
            done_ev = rec["done_ev"]
        if wait_s > 0.0 and not done_ev.is_set():
            done_ev.wait(timeout=wait_s)
        with self._lock:
            rec = self._jobs.get(jid)
            if rec is None:
                return None
            return self._snapshot_locked(rec)

    def stream_sse(self, jid, wfile, max_wait_s=60.0):
        """Stream Server-Sent Events (SSE) progress updates safely without re-acquiring _lock."""
        with self._lock:
            rec = self._jobs.get(jid)
        if rec is None:
            return False
        sent = 0
        deadline = time.time() + float(max_wait_s)
        last_ping = time.time()
        try:
            while True:
                with self._lock:
                    evs = list(rec["events"][sent:])
                    done = rec["done_ev"].is_set()
                    cur_status, cur_progress = rec["status"], rec["progress"]
                    final_snap = self._snapshot_locked(rec) if done else None
                for ev in evs:
                    line = f"event: progress\ndata: {json.dumps(ev)}\n\n".encode("utf-8")
                    wfile.write(line)
                    wfile.flush()
                    sent += 1
                    last_ping = time.time()
                if done:
                    end_line = f"event: complete\ndata: {json.dumps(final_snap)}\n\n".encode("utf-8")
                    wfile.write(end_line)
                    wfile.flush()
                    return True
                now = time.time()
                if now >= deadline:
                    payload = json.dumps({"status": cur_status, "progress": cur_progress})
                    wfile.write(f"event: timeout\ndata: {payload}\n\n".encode("utf-8"))
                    wfile.flush()
                    return True
                if now - last_ping >= 10.0:
                    wfile.write(b": keepalive\n\n")
                    wfile.flush()
                    last_ping = now
                rec["done_ev"].wait(timeout=0.25)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return True


DEFAULT_RECOOK_SCENE_HANDLE = "scn:" + "0" * 32 + ":0"
DEFAULT_RECOOK_SCENE_REVISION = "0" * 16
_VALID_ENGINE_TARGETS = frozenset({"UNITY", "UNREAL", "GODOT", "ALL"})
_MAX_PROGRAM_OPS = 32


def build_geonodes_recook_payload(payload):
    """Translate a lightweight /v1/geonodes-recook request into a validated scene_program payload."""
    if not isinstance(payload, dict):
        raise ValueError("geonodes-recook payload must be a JSON object")
    target = str(payload.get("target_object") or "").strip()
    if not target:
        raise ValueError("geonodes-recook requires a non-empty 'target_object'")
    if len(target) > 64:
        raise ValueError("geonodes-recook 'target_object' must be at most 64 characters")

    scene_target = str(payload.get("scene_handle") or payload.get("target") or DEFAULT_RECOOK_SCENE_HANDLE).strip()
    if not scene_target or scene_target.startswith("$") or len(scene_target) > 128:
        raise ValueError("geonodes-recook scene handle must be a valid non-alias document handle")
    scene_rev = str(payload.get("scene_revision") or DEFAULT_RECOOK_SCENE_REVISION).strip()
    if not scene_rev or len(scene_rev) > 128:
        raise ValueError("geonodes-recook scene_revision must be a bounded non-empty string")

    params = payload.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ValueError("geonodes-recook 'params' must be a JSON object")

    raw_mod = payload.get("modifier_name")
    mod_name = str(raw_mod).strip() if raw_mod is not None else ""
    if mod_name and len(mod_name) > 64:
        raise ValueError("geonodes-recook 'modifier_name' must be at most 64 characters")

    raw_out_dir = payload.get("output_dir")
    out_dir = str(raw_out_dir).strip() if raw_out_dir is not None else ""
    if out_dir and len(out_dir) > 512:
        raise ValueError("geonodes-recook 'output_dir' must be at most 512 characters")

    target_engine = str(payload.get("target_engine") or "ALL").strip().upper()
    if target_engine not in _VALID_ENGINE_TARGETS:
        raise ValueError(f"geonodes-recook 'target_engine' must be one of {sorted(_VALID_ENGINE_TARGETS)}")

    ops = []
    for pname, pval in params.items():
        pname_s = str(pname or "").strip()
        if not pname_s or len(pname_s) > 64:
            raise ValueError(f"Invalid geonodes-recook parameter name: {pname!r}")
        op_p = {"operation": "UPDATE_PARAM", "target_object": target, "param_name": pname_s}
        if mod_name:
            op_p["modifier_name"] = mod_name
        if isinstance(pval, bool):
            op_p["bool_val"] = pval
        elif isinstance(pval, int):
            if not (-100000 <= pval <= 100000):
                raise ValueError(f"Integer parameter {pname_s!r} out of bounds [-100000, 100000]")
            op_p["int_val"] = pval
        elif isinstance(pval, float):
            if not math.isfinite(pval) or not (-100000.0 <= pval <= 100000.0):
                raise ValueError(f"Float parameter {pname_s!r} must be finite and within [-100000, 100000]")
            op_p["float_val"] = float(pval)
        else:
            raise ValueError(f"Unsupported parameter value type for {pname!r}")
        ops.append({"kind": "engine_asset_link", "target": scene_target, "parameters": op_p})

    if out_dir:
        exp_p = {
            "operation": "EXPORT_ASSET_BRIDGE",
            "target_object": target,
            "target_engine": target_engine,
            "output_dir": out_dir,
            "stream_glb": bool(payload.get("stream_glb", True)),
        }
        if mod_name:
            exp_p["modifier_name"] = mod_name
        ops.append({"kind": "engine_asset_link", "target": scene_target, "parameters": exp_p})

    if not ops:
        insp_p = {"operation": "INSPECT_PARAMS", "target_object": target}
        if mod_name:
            insp_p["modifier_name"] = mod_name
        ops.append({"kind": "engine_asset_link", "target": scene_target, "parameters": insp_p})

    if len(ops) > _MAX_PROGRAM_OPS:
        raise ValueError(f"geonodes-recook generates {len(ops)} operations (max {_MAX_PROGRAM_OPS} per program)")

    read_set = list(payload.get("read_set") or [])
    write_set = list(payload.get("write_set") or [])
    if not any(isinstance(e, dict) and e.get("handle") == scene_target for e in write_set):
        write_set.append({"handle": scene_target, "revision": scene_rev})

    out = dict(payload)
    out["program"] = {
        "mode": "APPLY",
        "read_set": read_set,
        "write_set": write_set,
        "operations": ops,
    }
    if bool(payload.get("stream_glb", True)) and not out.get("export_format"):
        out["export_format"] = "GLB"
    return out


def _path_param(name, desc=""):
    return {"name": name, "in": "path", "required": True, "description": desc, "schema": {"type": "string"}}


def build_openapi_schema(routes):
    """Generate a valid OpenAPI 3.1 JSON schema describing all angelo-server endpoints."""
    job_p = [_path_param("job_id", "Async job identifier")]
    job_file_p = [_path_param("job_id", "Job identifier"), _path_param("name", "Artifact basename")]
    sess_p = [_path_param("id", "Headless session identifier")]
    sess_file_p = [_path_param("id", "Session identifier"), _path_param("name", "Artifact basename")]
    tok_p = [_path_param("token", "Session preview token")]
    sha_p = [_path_param("sha256", "64-hex SHA-256 chunk digest")]
    conform_file_p = [_path_param("project", "Conform project name"), _path_param("name", "Output filename")]
    paths = {
        "/healthz": {"get": {"summary": "Supervisor process liveness probe", "responses": {"200": {"description": "Alive"}}}},
        "/pre-stop": {"get": {"summary": "Cloud lifecycle PreStop hook (parks active sessions before container termination)", "responses": {"200": {"description": "Parked"}}}},
        "/readyz": {"get": {"summary": "Worker pool readiness probe", "responses": {"200": {"description": "Ready"}, "503": {"description": "Degraded"}}}},
        "/health": {"get": {"summary": "Worker pool readiness & RAM telemetry", "responses": {"200": {"description": "Ready"}, "503": {"description": "Degraded"}}}},
        "/capabilities": {"get": {"summary": "List active routes and worker pool stats", "responses": {"200": {"description": "Capabilities"}}}},
        "/v1/openapi.json": {"get": {"summary": "OpenAPI 3.1 schema document", "responses": {"200": {"description": "OpenAPI JSON"}}}},
        "/v1/catalog": {"get": {"summary": "On-demand searchable action & studio feature catalog for coding agents", "parameters": [{"name": "q", "in": "query", "schema": {"type": "string"}}, {"name": "scope", "in": "query", "schema": {"type": "string", "enum": ["ACTION", "TOOL", "NODE_TYPE", "FEATURE"]}}, {"name": "family_index", "in": "query", "schema": {"type": "boolean"}}, {"name": "category", "in": "query", "schema": {"type": "string"}}, {"name": "include_schema", "in": "query", "schema": {"type": "boolean"}}, {"name": "limit", "in": "query", "schema": {"type": "integer"}}], "responses": {"200": {"description": "Matching actions or studio features"}}}},
        "/v1/jobs": {"post": {"summary": "Submit an async job to the warm worker pool", "responses": {"202": {"description": "Accepted"}, "429": {"description": "Queue busy"}}}},
        "/v1/jobs/{job_id}": {"parameters": job_p, "get": {"summary": "Poll status and result of an async job", "responses": {"200": {"description": "Job status"}}}},
        "/v1/jobs/{job_id}/cancel": {"parameters": job_p, "post": {"summary": "Cancel a queued or running async job", "responses": {"200": {"description": "Job cancellation state"}, "404": {"description": "Not found"}}}},
        "/v1/jobs/{job_id}/events": {"parameters": job_p, "get": {"summary": "Stream Server-Sent Events (SSE) progress for an async job", "responses": {"200": {"description": "SSE stream"}}}},
        "/v1/jobs/{job_id}/files/{name}": {"parameters": job_file_p, "get": {"summary": "Download a confined artifact produced by a job", "responses": {"200": {"description": "Binary artifact"}, "404": {"description": "Not found"}}}},
        "/v1/uploads": {"post": {"summary": "Upload a binary scene file (.blend/.glb/.usd) up to 256 MiB", "responses": {"201": {"description": "Uploaded"}, "413": {"description": "Payload too large"}}}},
        "/v1/cas/missing": {"post": {"summary": "Query which SHA-256 scene chunks are missing from server CAS cache", "responses": {"200": {"description": "Missing chunk hashes"}}}},
        "/v1/cas/chunks/{sha256}": {"parameters": sha_p, "put": {"summary": "Upload one SHA-256-verified scene chunk (optional zlib wire compression)", "responses": {"201": {"description": "Stored"}, "400": {"description": "Hash mismatch"}, "413": {"description": "Chunk too large"}}}},
        "/v1/cas/assemble": {"post": {"summary": "Reassemble CAS chunks into a staged upload_id for job submission", "responses": {"201": {"description": "Assembled"}, "409": {"description": "Missing chunks"}, "413": {"description": "Assembled size exceeds limit"}}}},
        "/v1/frame-store/stats": {"get": {"summary": "Read content-addressed Frame Store cache stats", "responses": {"200": {"description": "Frame store stats"}}}},
        "/v1/frame-store/clear": {"post": {"summary": "Clear all cached frames from the server Frame Store", "responses": {"200": {"description": "Cleared"}}}},
        "/v1/conform": {"post": {"summary": "Zero-Blender incremental NLE conform, audio mastering, and CAS timeline commit", "responses": {"200": {"description": "Conformed master video"}, "400": {"description": "Invalid timeline"}, "403": {"description": "Path outside allowed roots"}}}},
        "/v1/conform/{project}/files/{name}": {"parameters": conform_file_p, "get": {"summary": "Download a conformed master video produced by /v1/conform", "responses": {"200": {"description": "Video binary"}, "404": {"description": "Not found"}}}},
        "/v1/geonodes-recook": {"post": {"summary": "Live Geometry Nodes parameter recook + GLB stream for game engines", "responses": {"200": {"description": "Recooked asset"}}}},
        "/v1/mesh-to-hair": {"post": {"summary": "Convert sculpted or chroma-keyed GLB hair mesh into native Hair Curves (USD/ABC/BLEND) or Hair Cards (GLB)", "responses": {"200": {"description": "Converted hair groom"}, "422": {"description": "Validation/execution error"}}}},
        "/v1/sessions": {
            "get": {"summary": "List active stateful headless sessions and Codex runtime status", "responses": {"200": {"description": "Active sessions"}}},
            "post": {"summary": "Create a stateful headless 3D session (with optional Codex agent and live Three.js preview)", "responses": {"201": {"description": "Created"}, "403": {"description": "Agent disabled"}}},
        },
        "/v1/sessions/{id}": {
            "parameters": sess_p,
            "get": {"summary": "Inspect a stateful session and its current scene state", "responses": {"200": {"description": "Session state"}, "404": {"description": "Not found"}}},
            "delete": {"summary": "Close a stateful session and free its Blender worker and preview site", "responses": {"200": {"description": "Closed"}, "404": {"description": "Not found"}}},
        },
        "/v1/sessions/{id}/chat": {"parameters": sess_p, "post": {"summary": "Send a natural-language prompt to the session's Codex agent", "responses": {"200": {"description": "Turn complete"}, "403": {"description": "Agent disabled"}, "409": {"description": "Turn already in progress"}}}},
        "/v1/sessions/{id}/tool": {"parameters": sess_p, "post": {"summary": "Execute a direct typed Angelo tool on the stateful session (zero LLM RAM)", "responses": {"200": {"description": "Tool result"}, "422": {"description": "Tool error"}}}},
        "/v1/sessions/{id}/export": {"parameters": sess_p, "post": {"summary": "Export the current session scene (GLB/USD/ABC/FBX/OBJ/BLEND)", "responses": {"200": {"description": "Exported artifact"}}}},
        "/v1/sessions/{id}/save": {"parameters": sess_p, "post": {"summary": "Save a .blend checkpoint inside the confined session workspace", "responses": {"200": {"description": "Saved"}}}},
        "/v1/sessions/{id}/park": {"parameters": sess_p, "post": {"summary": "Checkpoint a session to disk and stop its worker (zero RAM while parked)", "responses": {"200": {"description": "Parked"}, "409": {"description": "Session busy"}}}},
        "/v1/sessions/{id}/wake": {"parameters": sess_p, "post": {"summary": "Wake a parked session and reload its SHA-256-verified checkpoint", "responses": {"200": {"description": "Running"}}}},
        "/v1/sessions/{id}/preview/refresh": {"parameters": sess_p, "post": {"summary": "Force refresh the session's live Three.js preview .glb", "responses": {"200": {"description": "Refreshed"}}}},
        "/v1/sessions/{id}/events": {"parameters": sess_p, "get": {"summary": "Stream Server-Sent Events (SSE) for agent deltas, tool progress, and preview updates", "responses": {"200": {"description": "SSE stream"}}}},
        "/v1/sessions/{id}/files/{name}": {"parameters": sess_file_p, "get": {"summary": "Download a confined artifact exported by a stateful session", "responses": {"200": {"description": "Binary artifact"}, "404": {"description": "Not found"}}}},
        "/v1/preview/{token}/": {"parameters": tok_p, "get": {"summary": "Token-scoped live Three.js 3D browser preview for a headless session", "responses": {"200": {"description": "HTML preview"}, "404": {"description": "Not found"}}}},
    }
    for r in sorted(routes.keys()):
        paths.setdefault(r, {"post": {"summary": f"Execute synchronous {routes[r]} job", "responses": {
            "200": {"description": "OK"},
            "422": {"description": "Validation/execution error"},
            "503": {"description": "Worker pool busy or queued past memory budget"},
            "504": {"description": "Worker timed out"},
            "507": {"description": "Worker exceeded hard memory limit (MEMORY_LIMIT_EXCEEDED)"},
        }}})
    for r in ("/v1/geonodes-recook", "/v1/mesh-to-hair", "/v1/sessions/{id}/tool", "/v1/sessions/{id}/export"):
        if r in paths and "post" in paths[r]:
            paths[r]["post"]["responses"].setdefault("503", {"description": "Worker pool busy"})
            paths[r]["post"]["responses"].setdefault("507", {"description": "Worker exceeded hard memory limit (MEMORY_LIMIT_EXCEEDED)"})
    return {
        "openapi": "3.1.0",
        "info": {"title": "Angelo Headless Server API", "version": "4.0.2"},
        "components": {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "Server bearer token (ANGELO_SERVER_AUTH_TOKEN), required on non-loopback hosts.",
                },
                "agentTokenAuth": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-Angelo-Agent-Token",
                    "description": "Ephemeral per-turn LLM gateway token required on /chat when --allow-request-agent-token is enabled.",
                },
            },
        },
        "paths": paths,
    }
