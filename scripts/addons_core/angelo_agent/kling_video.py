# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One Kling 4.5 video on a direct Kling AI API key, from inputs to a saved .mp4. No bpy.

Kling AI's asynchronous video API (verified 2026-12-22, ``https://kling.ai/document-api/``):

* Create: ``POST {base}/text-to-video/kling-4.5-preview`` or ``POST {base}/image-to-video/kling-4.5-preview``
  with ``Authorization: Bearer <API_KEY>`` answers ``{"code": 0, "data": {"id", "status": "submitted"}}``.
* Poll: ``GET {base}/tasks?task_ids={task_id}`` answers ``{"code": 0, "data": [{"id", "status", "message",
  "outputs": [{"type": "video", "id", "url", "duration", ...}]}]}``. Statuses: ``submitted``, ``processing``,
  ``succeeded``, ``failed``. Generated videos are retained for 30 days.
* Cancel: Kling 4.5 exposes no cancel endpoint; pressing Stop sets ``finishing`` and keeps following so a
  billed video is still downloaded and saved rather than discarded.
* Images go inline inside ``contents`` as raw Base64 strings (NO ``data:`` URI prefix per Kling docs) or
  validated public HTTPS URLs, PNG/JPEG only (max 30 MB each; total payload bounded by ``MAX_BODY`` /
  ``MAX_TEAM_BODY``).
"""

import base64
import json
import re
import time

from . import fal_video, kling_models
from .fal_video import (MAX_VIDEO, STATUS_FAILURES, TERMINAL_READS, TIMEOUT_SECONDS, VIDEO_FILE,
                        MonitoringPaused, _load, _write)
from .provider_errors import credential_values, error_detail
from .studio_http import GatewayRejection, GenerationCancelled, GenerationError, _headers, public_url, request_bytes
from .ui_text import n_

TASKS_ROUTE = "/tasks"
MAX_IMAGE = 30 * 1024 * 1024       # Kling 4.5 documented 30 MB per-image cap.
MAX_BODY = 60 * 1024 * 1024        # Bounded JSON payload limit for direct Kling calls.
MAX_TEAM_BODY = 30 * 1024 * 1024   # The team gateway's 32 MiB request cap.
SUPPORTED_MIMES = frozenset({"image/png", "image/jpeg"})
EXPIRED_LINK = frozenset({401, 403, 404, 410})
_TASK = re.compile(r"[A-Za-z0-9_-]{1,160}")
AGENT = "Angelo-MediaStudio/0.1"


def _call(binding, url, body=None, method=None, accept=(200, 201), transport=request_bytes):
    """One authenticated JSON request; renews a team token once on UNAUTHENTICATED, never retries submits."""
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")

    def once(headers):
        sent = dict(headers, Accept="application/json", **{"User-Agent": AGENT})
        if payload is not None:
            sent["Content-Type"] = "application/json"
        data = transport(url, body=payload, headers=sent, service=True, method=method, accept=accept)
        if not data:
            return {}, sent
        try:
            value = json.loads(data)
        except (ValueError, UnicodeError):
            raise GenerationError(n_("Kling AI returned an invalid response")) from None
        if not isinstance(value, dict):
            raise GenerationError(n_("Kling AI returned an invalid response"))
        return value, sent

    headers = _headers(binding)
    try:
        return once(headers)
    except GatewayRejection as refused:
        if refused.code != "UNAUTHENTICATED" or not binding.team:
            raise
    return once(_headers(binding, headers))


def task_id(value):
    if not isinstance(value, str) or not _TASK.fullmatch(value):
        raise GenerationError(n_("Kling AI returned an invalid task ID"))
    return value


def _frame_value(reference, transport):
    """Public HTTPS URL or raw Base64 (no data: prefix) for a PNG/JPEG frame."""
    if isinstance(reference, dict) and reference.get("url"):
        public_url(reference["url"])
        return reference["url"]
    data, mime = _load(reference, transport)
    if mime not in SUPPORTED_MIMES:
        raise GenerationError(n_("Kling AI supports PNG and JPEG frames (not WebP)"))
    if len(data) > MAX_IMAGE:
        raise GenerationError(n_("Each Kling AI frame must be at most 30 MB"))
    return base64.b64encode(data).decode("ascii")


def validate(model, prompt, options, inputs):
    inputs = inputs or {}
    placeholder = "https://api-singapore.klingai.com/angelo-placeholder.png"
    return kling_models.request(
        model, prompt, options,
        placeholder if inputs.get("first") else "",
        placeholder if inputs.get("last") else "",
        [placeholder] * len(inputs.get("references") or ()),
        inputs.get("videos") or (),
    )


def _service_error_detail(value, headers):
    info = {k: value[k] for k in ("code", "message") if value.get(k) not in (None, "")}
    return error_detail({"error": info} if info else value, credential_values(headers))


def _check_service_code(value, headers, template):
    code = value.get("code")
    if code not in (None, 0):
        detail = _service_error_detail(value, headers)
        raise GenerationError(template, detail=detail or str(code))


def generate(binding, model, prompt, options, inputs, directory, emit, cancel, transport=request_bytes,
             poll_interval=None, timeout=TIMEOUT_SECONDS):
    """Run ONE confirmed Kling AI video generation. Returns the asset's final fields."""
    inputs = inputs or {}
    validate(model, prompt, options, inputs)
    if model not in binding.model_ids:
        raise GenerationError(n_("This model is not available on the selected generation connection"))
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Kling AI"))
    first = _frame_value(inputs["first"], transport) if inputs.get("first") else ""
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Kling AI"))
    last = _frame_value(inputs["last"], transport) if inputs.get("last") else ""
    route, body = kling_models.request(model, prompt, options, first, last)
    if route not in kling_models.ENDPOINTS:
        raise GenerationError(n_("Choose a supported video model"))
    size, limit = len(json.dumps(body, ensure_ascii=False).encode("utf-8")), MAX_TEAM_BODY if binding.team else MAX_BODY
    if size > limit:
        raise GenerationError(
            n_("These images are too large to send to Kling AI together ({size} MB; at most {limit} MB); "
               "use smaller images"),
            size=f"{size / 2 ** 20:.0f}", limit=f"{limit / 2 ** 20:.0f}",
        )
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Kling AI"))
    emit({"status": "submitting"})
    value, headers = _call(binding, binding.url(route), body, transport=transport)
    _check_service_code(value, headers, n_("Kling AI couldn't start this video: {detail}"))
    data = value.get("data") if isinstance(value.get("data"), dict) else {}
    try:
        identity = task_id(data.get("id"))
    except GenerationError:
        raise GenerationError(
            n_("Kling AI accepted the request but returned no task ID; check your Kling AI console before trying again")
        ) from None
    emit({"kling_task": identity, "task_id": identity, "status": "queued", "progress": 5})
    return follow(binding, identity, directory, emit, cancel, transport, poll_interval, timeout)


def _find_task_entry(value, identity):
    data = value.get("data")
    if isinstance(data, dict):
        return data if not data.get("id") or str(data.get("id")) == identity else None
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and str(item.get("id") or "") == identity:
                return item
        if len(data) == 1 and isinstance(data[0], dict) and not data[0].get("id"):
            return data[0]
    return None


def _extract_video_url(entry):
    outputs = entry.get("outputs")
    if isinstance(outputs, list):
        for item in outputs:
            if isinstance(item, dict) and item.get("type") == "video" and isinstance(item.get("url"), str):
                return item["url"]
        for item in outputs:
            if isinstance(item, dict) and isinstance(item.get("url"), str):
                return item["url"]
    return None


def follow(binding, identity, directory, emit, cancel, transport=request_bytes, poll_interval=None,
           timeout=TIMEOUT_SECONDS, finishing=False):
    """Follow a submitted Kling AI task to its saved video (also the resume path)."""
    identity = task_id(identity)
    poll_interval = fal_video.POLL_SECONDS if poll_interval is None else poll_interval
    deadline, url = time.monotonic() + timeout, binding.url(f"{TASKS_ROUTE}?task_ids={identity}")
    failures, first = 0, True
    emit = fal_video.changes_only(emit)
    while True:
        wait = 0 if first else poll_interval if failures == 0 else min(60, poll_interval * 2 ** failures)
        first = False
        if cancel.wait(wait):
            if cancel.closing or not cancel.remote:
                raise MonitoringPaused("Monitoring paused; the saved task resumes later")
            finishing = True   # Kling AI has no cancel endpoint: it finishes, is billed, and is saved.
            cancel.clear()
        if time.monotonic() > deadline:
            raise MonitoringPaused("Kling AI is still working on this video; monitoring paused")
        try:
            value, headers = _call(binding, url, transport=transport)
        except GatewayRejection as refused:
            if refused.code not in {"RATE_LIMITED", "UNAVAILABLE"}:
                raise
            if cancel.wait(min(30 if refused.retry_after is None else refused.retry_after, 120)):
                cancel.set()
            continue
        except GenerationError as error:
            if getattr(error, "status", None) in {404, 410}:
                raise GenerationError(
                    n_("Kling AI no longer holds task {task} (tasks are kept for 30 days); check your Kling AI console"),
                    task=identity,
                ) from None
            if getattr(error, "status", None) in TERMINAL_READS:
                raise
            failures += 1
            if failures >= STATUS_FAILURES:
                raise MonitoringPaused("Kling AI can't be reached; monitoring paused") from None
            continue
        failures = 0
        _check_service_code(value, headers, n_("Kling AI couldn't read this video task: {detail}"))
        entry = _find_task_entry(value, identity)
        if entry is None:
            raise GenerationError(
                n_("Kling AI no longer holds task {task} (tasks are kept for 30 days); check your Kling AI console"),
                task=identity,
            )
        status = str(entry.get("status") or "").strip().lower()
        if status in {"submitted", "processing"}:
            emit({"status": "finishing" if finishing else "queued" if status == "submitted" else "generating",
                  "progress": 5 if status == "submitted" else 50})
            continue
        if status in {"succeeded", "succeed"}:
            break
        if status in {"cancelled", "canceled"}:
            raise GenerationCancelled(n_("Cancelled at Kling AI"))
        if status == "failed":
            msg = entry.get("message")
            detail = error_detail({"error": {"message": msg}}, credential_values(headers)) if msg else ""
            raise GenerationError(n_("Kling AI couldn't make this video: {detail}"), detail=detail or status)
        raise GenerationError(n_("Kling AI returned an unknown task status"))
    emit({"status": "downloading", "progress": 95})
    video = _extract_video_url(entry)
    if not isinstance(video, str):
        raise GenerationError(
            n_("Kling AI finished but returned no video; check your Kling AI console before trying again")
        )
    try:
        public_url(video)
        data = transport(video, limit=MAX_VIDEO, timeout=600)
    except GenerationError as error:
        unusable = getattr(error, "status", None) in EXPIRED_LINK or not video.startswith("https://")
        if unusable:
            raise GenerationError(
                n_("Kling AI's video link can't be used (links last 30 days); find task {task} in your Kling AI console"),
                task=identity,
            ) from None
        raise MonitoringPaused("The video couldn't be downloaded yet; monitoring paused") from None
    if len(data) < 12 or data[4:8] != b"ftyp":
        raise GenerationError(n_("Kling AI returned a file that isn't an MP4 video"))
    _write(directory, VIDEO_FILE, data, identity)
    return {"status": "ready", "progress": 100, "files": [VIDEO_FILE], "thumbnail": ""}
