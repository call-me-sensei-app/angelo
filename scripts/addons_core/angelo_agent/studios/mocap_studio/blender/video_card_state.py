# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Animator Pack Video MoCap snapshot polling helper (throttled, non-hashing, translated)."""

from __future__ import annotations

import time

from ....ui_text import iface_, n_

_PHASE_LABELS = {
    "downloading": n_("downloading"),
    "verifying": n_("verifying SHA-256"),
    "installing": n_("installing runtime"),
    "preparing": n_("preparing"),
    "failed": n_("failed"),
    "cancelled": n_("cancelled"),
}
_ERR_LABELS = {
    "offline": n_("offline mode is active"),
    "network": n_("network error"),
    "checksum": n_("checksum mismatch"),
    "space": n_("insufficient disk space"),
    "io": n_("disk I/O error"),
}
_JOB_STAGE_LABELS = {
    "queued": n_("queued"),
    "starting": n_("starting worker"),
    "running": n_("capturing & solving"),
    "stopping": n_("cancelling"),
}


def poll_video_capture_state(cache: dict, scene, arm) -> dict:
    """Collect Video MoCap pack readiness, background download progress, job state, face mesh & grants."""
    now = time.monotonic()
    setup_running = False
    setup_failed = False
    setup_status = ""
    try:
        from .... import motion_setup
        su = motion_setup.current("video_capture") or motion_setup.latest("video_capture")
        if su is not None:
            st = su.state or {}
            ph = str(st.get("phase") or "downloading")
            if su.running():
                setup_running = True
                done_b = int(st.get("done") or 0)
                tot_b = int(st.get("total") or 0)
                if ph == "downloading" and tot_b > 0:
                    pct = min(100, int(round(100.0 * done_b / tot_b)))
                    setup_status = iface_("Downloading Video Capture ({pct}%)…", pct=pct)
                else:
                    ph_lbl = iface_(_PHASE_LABELS.get(ph, ph))
                    setup_status = iface_("Setting up Video Capture ({phase})…", phase=ph_lbl)
            elif ph == "failed":
                setup_failed = True
                raw_err = str(st.get("error") or "io")
                err_lbl = iface_(_ERR_LABELS.get(raw_err, raw_err))
                setup_status = iface_("Video Capture setup failed ({err})", err=err_lbl)
            elif ph == "cancelled":
                setup_failed = True
                setup_status = iface_("Video Capture setup cancelled")
    except Exception:
        pass

    if (now - float(cache.get("ts", 0.0))) > 2.5 or (cache.get("was_running") and not setup_running):
        try:
            from ..capture.worker.video_worker import probe_video_backends
            probe = probe_video_backends(fast=True)
            cache["vid_ready"] = bool(probe.get("video_capture_ready"))
            cache["gnm_body_ready"] = bool(probe.get("gnm_body_ready"))
        except Exception:
            cache["vid_ready"] = False
            cache["gnm_body_ready"] = False
        cache["ts"] = now
    cache["was_running"] = setup_running

    job_id, job_status = "", ""
    last_result, last_warning, last_error = "", "", ""
    try:
        from .... import job_ui
        mgr = job_ui.manager(create=False)
        if mgr is not None:
            recs = list(reversed(mgr.records()))
            for rec in recs:
                if rec.get("kind") != "MOCAP_VIDEO":
                    continue
                status = str(rec.get("status") or "")
                if status in ("queued", "starting", "running", "stopping"):
                    job_id = str(rec.get("id") or "")
                    pct = int(round(100.0 * float(rec.get("progress") or 0.0)))
                    stage_lbl = iface_(_JOB_STAGE_LABELS.get(status, status))
                    job_status = iface_("Video MoCap: {stage} ({pct}%)", stage=stage_lbl, pct=pct)
                    break
                if status == "done" and not last_result and not last_error:
                    res = rec.get("result") or {}
                    frames = int(res.get("frames") or 0)
                    fps = float(res.get("fps") or 0.0)
                    tgt = str(res.get("target") or (res.get("gnm_preview_object") or ""))
                    last_result = (
                        iface_("Last capture: {frames}f @ {fps:.0f}fps -> {tgt}", frames=frames, fps=fps or 30.0, tgt=tgt)
                        if tgt
                        else iface_("Last capture complete ({frames} frames)", frames=frames)
                    )
                    warns = [str(w) for w in (res.get("warnings") or ()) if w]
                    if warns:
                        last_warning = warns[0]
                    break
                if status in ("failed", "cancelled") and not last_result and not last_error:
                    reason = str(rec.get("error") or rec.get("message") or status)
                    last_error = iface_("Last capture {status}: {reason}", status=status, reason=reason)
                    break
    except Exception:
        pass

    face_mesh = ""
    if scene is not None and arm is not None:
        try:
            from .... import job_mocap_video
            fm = job_mocap_video._find_child_face_mesh(scene, arm)
            if fm is not None:
                face_mesh = str(fm.name)
        except Exception:
            pass

    pending = ()
    try:
        from ..capture.gate import default_gate
        reqs = default_gate().pending_requests()
        pending = tuple(
            (str(r.get("request_id") or ""), str(r.get("grant_class") or ""), str(r.get("reason") or ""))
            for r in reqs
        )
    except Exception:
        pass

    return {
        "video_capture_ready": bool(cache.get("vid_ready")),
        "gnm_body_ready": bool(cache.get("gnm_body_ready")),
        "video_setup_running": setup_running,
        "video_setup_failed": setup_failed,
        "video_setup_status": setup_status,
        "video_job_id": job_id,
        "video_job_status": job_status,
        "video_last_result": last_result,
        "video_last_warning": last_warning,
        "video_last_error": last_error,
        "video_face_mesh": face_mesh,
        "pending_mocap_grants": pending,
    }
