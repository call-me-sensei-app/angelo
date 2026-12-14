# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One HappyWan video on an Alibaba Cloud Model Studio key, from inputs to a saved .mp4. No bpy.

Alibaba Cloud Model Studio's asynchronous video API (read 2026-12-10):

* ``POST {base}/services/aigc/video-generation/video-synthesis`` with ``X-DashScope-Async: enable``
  answers ``{"output": {"task_id", "task_status": "PENDING"}, "request_id"}``.
* ``GET {base}/tasks/{task_id}`` answers ``output.task_status`` (``PENDING``, ``RUNNING``, ``SUCCEEDED``,
  ``FAILED``, ``CANCELED``, ``UNKNOWN``), error ``output.code`` / ``output.message`` on failure, and
  ``output.video_url`` on success (valid 24 hours).
* ``POST {base}/tasks/{task_id}/cancel`` cancels a task still ``PENDING`` without deleting a finished
  video, so Stop asks Model Studio to cancel once and keeps following: a task that had already started
  finishes, is billed, and is downloaded rather than discarded.

``{base}`` is the connection's validated workspace URL
(``https://{workspace_id}.{region}.maas.aliyuncs.com/api/v1``) or the team gateway route
(``/v1/alibaba``). Images go inline as ``data:<mime>;base64,...`` URIs inside the one non-retried submit.
"""

import base64
import json
import re
import time

from . import alibaba_models, fal_video
from .fal_video import (MAX_VIDEO, STATUS_FAILURES, TERMINAL_READS, TIMEOUT_SECONDS, VIDEO_FILE,
                        MonitoringPaused, _load, _write)
from .provider_errors import credential_values, error_detail
from .studio_http import GatewayRejection, GenerationCancelled, GenerationError, _headers, public_url, request_bytes
from .ui_text import n_

CREATE_ROUTE = "/services/aigc/video-generation/video-synthesis"
TASK_ROUTE = "/tasks"
MAX_BODY = 60 * 1024 * 1024        # Keep total inline base64 payload comfortably bounded.
MAX_TEAM_BODY = 30 * 1024 * 1024   # The team gateway's 32 MiB body cap.
EXPIRED_LINK = {401, 403, 404, 410}
_TASK = re.compile(r"[A-Za-z0-9_-]{1,160}")
AGENT = "Angelo-MediaStudio/0.1"


def _call(binding, url, body=None, method=None, extra_headers=None, accept=(200, 201), transport=request_bytes):
    """One authenticated JSON request; renews a team token once on UNAUTHENTICATED, never retries submits."""
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")

    def once(headers):
        sent = dict(headers, Accept="application/json", **{"User-Agent": AGENT})
        if extra_headers:
            sent.update(extra_headers)
        if payload is not None:
            sent["Content-Type"] = "application/json"
        data = transport(url, body=payload, headers=sent, service=True, method=method, accept=accept)
        if not data:
            return {}, sent
        try:
            value = json.loads(data)
        except (ValueError, UnicodeError):
            raise GenerationError(n_("Alibaba Model Studio returned an invalid response")) from None
        if not isinstance(value, dict):
            raise GenerationError(n_("Alibaba Model Studio returned an invalid response"))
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
        raise GenerationError(n_("Alibaba Model Studio returned an invalid task ID"))
    return value


def _data_uri(reference, transport):
    data, mime = _load(reference, transport)
    return "data:" + mime + ";base64," + base64.b64encode(data).decode("ascii")


def validate(model, prompt, options, inputs):
    placeholder = "https://maas.aliyuncs.com/angelo-placeholder.png"
    return alibaba_models.request(
        model, prompt, options,
        placeholder if inputs.get("first") else "",
        placeholder if inputs.get("last") else "",
        [placeholder] * len(inputs.get("references") or ()),
        inputs.get("videos") or (),
    )


def cancel_task(binding, identity, transport=request_bytes):
    """Best-effort cancel of a still-queued task; a running or finished task is never deleted."""
    try:
        _call(binding, binding.url(f"{TASK_ROUTE}/{task_id(identity)}/cancel"),
              body={}, method="POST", accept=(200, 201, 202, 204), transport=transport)
    except (GatewayRejection, GenerationError):
        pass


def generate(binding, model, prompt, options, inputs, directory, emit, cancel, transport=request_bytes,
             poll_interval=None, timeout=TIMEOUT_SECONDS):
    """Run ONE confirmed generation; ``inputs`` as ``fal_video.generate``'s. Returns the asset's final fields."""
    validate(model, prompt, options, inputs)
    if model not in binding.model_ids:
        raise GenerationError(n_("This model is not available on the selected generation connection"))
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Alibaba Model Studio"))
    first = _data_uri(inputs["first"], transport) if inputs.get("first") else ""
    last = _data_uri(inputs["last"], transport) if inputs.get("last") else ""
    references = [_data_uri(r, transport) for r in inputs.get("references") or ()]
    _route, body = alibaba_models.request(model, prompt, options, first, last, references)
    size, limit = len(json.dumps(body, ensure_ascii=False).encode("utf-8")), MAX_TEAM_BODY if binding.team else MAX_BODY
    if size > limit:
        raise GenerationError(
            n_("These images are too large to send to Alibaba Model Studio together ({size} MB; at most {limit} MB); "
               "use fewer or smaller images"),
            size=f"{size / 2 ** 20:.0f}", limit=f"{limit / 2 ** 20:.0f}",
        )
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Alibaba Model Studio"))
    emit({"status": "submitting"})
    value, headers = _call(binding, binding.url(CREATE_ROUTE), body,
                           extra_headers={"X-DashScope-Async": "enable"}, transport=transport)
    if value.get("code") and not (isinstance(value.get("output"), dict) and value["output"].get("task_id")):
        detail = error_detail(value, credential_values(headers))
        raise GenerationError(n_("Alibaba Model Studio couldn't start this video: {detail}"),
                              detail=detail or str(value.get("code")))
    output = value.get("output") if isinstance(value.get("output"), dict) else {}
    try:
        identity = task_id(output.get("task_id"))
    except GenerationError:
        raise GenerationError(
            n_("Alibaba Model Studio accepted the request but returned no task ID; check your Model Studio console "
               "before trying again")) from None
    emit({"alibaba_task": identity, "task_id": identity, "status": "queued", "progress": 5})
    return follow(binding, identity, directory, emit, cancel, transport, poll_interval, timeout)


def follow(binding, identity, directory, emit, cancel, transport=request_bytes, poll_interval=None,
           timeout=TIMEOUT_SECONDS):
    """Follow a created Model Studio task to its saved video (also the resume path)."""
    poll_interval = fal_video.POLL_SECONDS if poll_interval is None else poll_interval
    deadline, url = time.monotonic() + timeout, binding.url(f"{TASK_ROUTE}/{task_id(identity)}")
    failures, asked, first = 0, False, True
    emit = fal_video.changes_only(emit)
    while True:
        wait = 0 if first else poll_interval if failures == 0 else min(60, poll_interval * 2 ** failures)
        first = False
        if cancel.wait(wait):
            if cancel.closing or not cancel.remote:
                raise MonitoringPaused("Monitoring paused; the saved task resumes later")
            if not asked:
                asked = True
                cancel_task(binding, identity, transport)
                emit({"status": "cancelling"})
            cancel.clear()   # Keep following: a running task finishes, is billed, and is saved.
        if time.monotonic() > deadline:
            raise MonitoringPaused("Alibaba Model Studio is still working on this video; monitoring paused")
        try:
            value, headers = _call(binding, url, transport=transport)
        except GatewayRejection as refused:
            if refused.code not in {"RATE_LIMITED", "UNAVAILABLE"}:
                raise
            if cancel.wait(min(30 if refused.retry_after is None else refused.retry_after, 120)):
                cancel.set()
            continue
        except GenerationError as error:
            if getattr(error, "status", None) in TERMINAL_READS:
                raise
            failures += 1
            if failures >= STATUS_FAILURES:
                raise MonitoringPaused("Alibaba Model Studio can't be reached; monitoring paused") from None
            continue
        failures = 0
        output = value.get("output") if isinstance(value.get("output"), dict) else {}
        status = str(output.get("task_status") or "").upper()
        if value.get("code") and not status:
            detail = error_detail(value, credential_values(headers))
            raise GenerationError(n_("Alibaba Model Studio couldn't read this video task: {detail}"),
                                  detail=detail or str(value.get("code")))
        if status in {"PENDING", "RUNNING"}:
            emit({"status": "cancelling" if asked else "queued" if status == "PENDING" else "generating",
                  "progress": 5 if status == "PENDING" else 50})
            continue
        if status == "SUCCEEDED":
            break
        if status == "CANCELED":
            raise GenerationCancelled(n_("Cancelled at Alibaba Model Studio"))
        if status == "UNKNOWN":
            raise GenerationError(
                n_("Alibaba Model Studio no longer holds task {task} (tasks last 24 hours); check your Model Studio "
                   "console"), task=identity)
        if status == "FAILED":
            detail = error_detail({"error": {"code": output.get("code"), "message": output.get("message")}},
                                  credential_values(headers))
            raise GenerationError(n_("Alibaba Model Studio couldn't make this video: {detail}"), detail=detail or status)
        raise GenerationError(n_("Alibaba Model Studio returned an unknown task status"))
    emit({"status": "downloading", "progress": 95})
    video = output.get("video_url")
    if not isinstance(video, str):
        raise GenerationError(
            n_("Alibaba Model Studio finished but returned no video; check your Model Studio console before trying again"))
    try:
        public_url(video)
        data = transport(video, limit=MAX_VIDEO, timeout=600)
    except GenerationError as error:
        unusable = getattr(error, "status", None) in EXPIRED_LINK or not video.startswith("https://")
        if unusable:
            raise GenerationError(
                n_("Alibaba Model Studio's video link can't be used (links last 24 hours); find task {task} in your "
                   "Model Studio console"), task=identity) from None
        raise MonitoringPaused("The video couldn't be downloaded yet; monitoring paused") from None
    if len(data) < 12 or data[4:8] != b"ftyp":
        raise GenerationError(n_("Alibaba Model Studio returned a file that isn't an MP4 video"))
    _write(directory, VIDEO_FILE, data, identity)
    return {"status": "ready", "progress": 100, "files": [VIDEO_FILE], "thumbnail": ""}
