# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Atomic Render Queue state store, progress/ETA reader, and HTML-escaped Director Review Sheet (NO_NUMPY_OK)."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import shutil
import time
import urllib.parse
import uuid

QUEUE_FILENAME = "queue.json"
PROGRESS_FILENAME = "progress.jsonl"
LOG_FILENAME = "worker.log"
PAUSE_FLAG_FILENAME = "pause.flag"

TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def safe_job_paths(queue_root, job_id):
    """Derive all per-job paths strictly under ``queue_root/jobs/<validated_job_id>`` (never trusts persisted paths)."""
    jid = str(job_id or "")
    if not _JOB_ID_RE.match(jid):
        raise ValueError(f"Invalid render queue job_id: {jid!r}")
    root = Path(queue_root).resolve()
    j_dir = (root / "jobs" / jid).resolve()
    try:
        j_dir.relative_to(root)
    except ValueError as err:
        raise ValueError(f"Job directory escapes queue root: {j_dir}") from err
    return {
        "job_dir": j_dir,
        "spec_path": j_dir / "job_spec.json",
        "progress_path": j_dir / PROGRESS_FILENAME,
        "log_path": j_dir / LOG_FILENAME,
        "pause_flag": j_dir / PAUSE_FLAG_FILENAME,
    }


def atomic_write_json(path, data, *, retries=5):
    """Write JSON atomically via temp file + fsync + os.replace with Windows lock retry."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.parent / f".{p.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    payload = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
    with tmp.open("wb") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    last_err = None
    for attempt in range(max(1, int(retries))):
        try:
            os.replace(tmp, p)
            return
        except PermissionError as err:
            last_err = err
            time.sleep(0.02 * (attempt + 1))
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass
    if last_err is not None:
        raise last_err


def read_progress_jsonl(progress_path):
    """Parse completed frame records & timing from ``progress.jsonl``."""
    p = Path(progress_path)
    if not p.is_file():
        return {"frames_done": 0, "completed_frames": [], "last_frame_s": None, "avg_frame_s": None, "last_image": None, "last_event": None}
    completed = []
    durations = []
    last_image = None
    last_event = None
    try:
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                last_event = rec
                if rec.get("event") == "frame_done":
                    fr = int(rec.get("frame", 0))
                    if fr not in completed:
                        completed.append(fr)
                    dur = rec.get("elapsed_s")
                    if not rec.get("skipped") and isinstance(dur, (int, float)) and dur > 0.0:
                        durations.append(float(dur))
                    if rec.get("image_path"):
                        last_image = str(rec["image_path"])
    except OSError:
        pass
    avg_s = (sum(durations) / len(durations)) if durations else None
    return {
        "frames_done": len(completed),
        "completed_frames": sorted(completed),
        "last_frame_s": round(durations[-1], 3) if durations else None,
        "avg_frame_s": round(avg_s, 3) if avg_s is not None else None,
        "last_image": last_image,
        "last_event": last_event,
    }


class RenderQueueStore:
    """Foreground-only atomic queue state manager (cross-platform macOS/Windows/Linux)."""

    def __init__(self, root_dir, *, create=True):
        self.root = Path(root_dir).resolve()
        if create:
            self.root.mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / QUEUE_FILENAME

    def load(self):
        if not self.state_path.is_file():
            return {"version": 1, "jobs": []}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception as err:
            # Never silently return empty on corrupt JSON (that would wipe the queue on next save!).
            # Back up the corrupt file best-effort and raise an explicit error.
            try:
                bak = self.state_path.with_name(f"{QUEUE_FILENAME}.corrupt.{int(time.time())}")
                shutil.copy2(self.state_path, bak)
            except OSError:
                pass
            raise ValueError(f"Corrupt render queue file {self.state_path}: {err}") from err
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise ValueError(f"Invalid render queue schema in {self.state_path}")
        return data

    def save(self, data):
        self.root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.state_path, data)

    def add_job(self, job_record):
        state = self.load()
        state["jobs"].append(job_record)
        self.save(state)
        return job_record

    def get_job(self, job_id):
        state = self.load()
        return next((j for j in state["jobs"] if j.get("job_id") == job_id), None)

    def update_job(self, job_id, **fields):
        state = self.load()
        for j in state["jobs"]:
            if j.get("job_id") == job_id:
                j.update(fields)
                j["updated_at"] = round(time.time(), 3)
                self.save(state)
                return j
        return None

    def reorder(self, ordered_ids):
        state = self.load()
        by_id = {j["job_id"]: j for j in state["jobs"]}
        new_list = [by_id[jid] for jid in ordered_ids if jid in by_id]
        seen = {j["job_id"] for j in new_list}
        new_list.extend(j for j in state["jobs"] if j["job_id"] not in seen)
        state["jobs"] = new_list
        self.save(state)
        return [j["job_id"] for j in new_list]

    def clear_done(self):
        state = self.load()
        kept = [j for j in state["jobs"] if j.get("state") not in TERMINAL_STATES]
        removed = len(state["jobs"]) - len(kept)
        state["jobs"] = kept
        self.save(state)
        return removed

    def summarize_jobs(self):
        """Return live enriched status rows including ``frames_done/total``, ``eta_s`` (None until 1 frame completes), and ``log_path``."""
        state = self.load()
        out = []
        for j in state["jobs"]:
            try:
                jp = safe_job_paths(self.root, j.get("job_id"))
                prog_p = jp["progress_path"]
                log_p = str(jp["log_path"])
            except ValueError:
                prog_p = ""
                log_p = None
            prog = read_progress_jsonl(prog_p)
            f0 = int(j.get("frame_start") if j.get("frame_start") is not None else 1)
            f1 = int(j.get("frame_end") if j.get("frame_end") is not None else f0)
            step = max(1, int(j.get("frame_step", 1)))
            total = max(1, ((f1 - f0) // step) + 1)
            done = min(total, int(prog["frames_done"]))
            rem = max(0, total - done)
            eta_s = round(rem * prog["avg_frame_s"], 2) if (done >= 1 and prog["avg_frame_s"] is not None and rem > 0) else None
            eff_state = j.get("state", "QUEUED")
            last_ev = prog.get("last_event")
            if eff_state == "RUNNING" and isinstance(last_ev, dict):
                ev_type = last_ev.get("event")
                if ev_type == "completed":
                    eff_state = "COMPLETED"
                elif ev_type == "paused":
                    eff_state = "PAUSED"
                elif ev_type == "error":
                    eff_state = "FAILED"
            out.append({
                "job_id": j["job_id"],
                "label": j.get("label") or j["job_id"],
                "state": eff_state,
                "scene_name": j.get("scene_name"),
                "camera_name": j.get("camera_name"),
                "take_name": j.get("take_name"),
                "frames_done": done,
                "frames_total": total,
                "eta_s": eta_s,
                "last_image": prog["last_image"],
                "log_path": log_p,
                "output_dir": j.get("output_dir"),
                "keep_viewport_smooth": bool((j.get("overrides") or {}).get("keep_viewport_smooth", True)),
            })
        return out


def generate_review_sheet_html(jobs_summary, output_path):
    """Write a self-contained Director A/B HTML Review Sheet with strict HTML escaping & image thumbnails."""
    out_p = Path(output_path).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    cards = []
    for j in jobs_summary:
        label = html.escape(str(j.get("label") or j.get("job_id") or "Job"))
        state = html.escape(str(j.get("state") or "UNKNOWN"))
        scene = html.escape(str(j.get("scene_name") or "-"))
        cam = html.escape(str(j.get("camera_name") or "-"))
        take = html.escape(str(j.get("take_name") or "Base"))
        frames = f"{int(j.get('frames_done', 0))}/{int(j.get('frames_total', 1))}"
        img_path = j.get("last_image")
        if img_path:
            ip = Path(img_path)
            safe_name = html.escape(ip.name)
            img_tag = ""
            if ip.is_file() and ip.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                try:
                    rel = os.path.relpath(str(ip.resolve()), str(out_p.parent)).replace("\\", "/")
                    src = html.escape(urllib.parse.quote(rel, safe="/:._-"))
                    img_tag = f'<img src="{src}" alt="{safe_name}" style="max-width:100%;max-height:220px;border-radius:4px;display:block;margin:0 auto 6px;">'
                except Exception:
                    img_tag = ""
            thumb = f'<div class="thumb">{img_tag}<code>{safe_name}</code></div>'
        else:
            thumb = '<div class="thumb muted">No frame rendered yet</div>'
        cards.append(
            f'<div class="card">'
            f'<div class="hdr"><strong>{label}</strong><span class="badge">{state}</span></div>'
            f'{thumb}'
            f'<div class="meta">Scene: {scene} · Camera: {cam} · Take: {take} · Frames: {frames}</div>'
            f'</div>'
        )
    body = "\n".join(cards) if cards else '<p class="muted">No render queue jobs recorded.</p>'
    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Angelo Render Queue — Director Review Sheet</title>
<style>
body {{ font-family: system-ui, -apple-system, sans-serif; background: #14161a; color: #e8ecf2; margin: 24px; }}
h1 {{ font-size: 20px; margin: 0 0 16px; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; }}
.card {{ background: #1e2229; border: 1px solid #2e3440; border-radius: 10px; padding: 12px; }}
.hdr {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }}
.badge {{ background: #2d3748; padding: 2px 8px; border-radius: 999px; font-size: 11px; }}
.thumb {{ background: #111317; border-radius: 6px; padding: 18px 10px; text-align: center; margin-bottom: 8px; word-break: break-all; }}
.meta {{ font-size: 12px; color: #9aa5b5; }}
.muted {{ color: #7e8a9a; }}
</style>
</head>
<body>
<h1>Angelo Background Render Queue — Director A/B Review Sheet</h1>
<div class="grid">{body}</div>
</body>
</html>
"""
    out_p.write_text(doc, encoding="utf-8")
    return str(out_p)
