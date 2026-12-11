# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One Magnific / Freepik image-finishing task, from inputs to a saved image file. No bpy.

Freepik / Magnific asynchronous API lifecycle (verified 2026-12-10):

* ``POST {base}{endpoint}`` sends raw base64 image payloads and answers
  ``{"data": {"task_id": "...", "status": "CREATED"}}`` (one non-retried submit).
* The task record ``{"task_id", "endpoint"}`` is persisted via ``emit`` before any status poll.
* ``GET {base}{endpoint}/{task_id}`` polls ``CREATED`` / ``IN_PROGRESS`` / ``COMPLETED`` / ``FAILED``
  with ``endpoint`` strictly validated against ``magnific_models.ENDPOINTS`` and ``task_id`` against
  ``[A-Za-z0-9_-]{1,160}``.
* On ``COMPLETED``, the output URL from ``data.generated[0]`` (or ``data.result_url``) is fetched
  without authentication headers, checked for PNG/JPEG/WebP magic bytes, and installed atomically
  as ``image-1.<ext>`` via ``fal_video._write``.
"""

import base64
import json
import re
import time
from pathlib import Path

from . import fal_video, magnific_models
from .fal_video import STATUS_FAILURES, TERMINAL_READS, TIMEOUT_SECONDS, MonitoringPaused, _write
from .provider_errors import REDACTED, credential_values, error_detail, sanitize
from .references import image_type
from .studio_http import GatewayRejection, GenerationCancelled, GenerationError, _headers, public_url, request_bytes
from .ui_text import n_

MAX_BODY = 60 * 1024 * 1024
MAX_TEAM_BODY = 30 * 1024 * 1024
MAX_IMAGE = 64 * 1024 * 1024
EXPIRED_LINK = frozenset({401, 403, 404, 410})
_TASK = re.compile(r"[A-Za-z0-9_-]{1,160}")
_KEY_HEADER_RE = re.compile(r"\bx-freepik-api-key\s*[:=]\s*\S+", re.IGNORECASE)
_BEARER_RE = re.compile(r"\bBearer\s+\S+", re.IGNORECASE)
AGENT = "Angelo-MediaStudio/0.1"


def _secrets(headers):
    values = list(credential_values(headers))
    for name, value in (headers or {}).items():
        if not isinstance(value, str):
            continue
        low = name.lower()
        if low in {"x-freepik-api-key", "authorization"} and value.strip():
            values.append(value.strip())
            scheme, _, token = value.strip().partition(" ")
            if token.strip() and scheme.isalpha():
                values.append(token.strip())
    return tuple(dict.fromkeys(v for v in values if v))


def _redact(text, binding=None, headers=None):
    cleaned = str(text or "")
    for secret in sorted(_secrets(headers), key=len, reverse=True):
        cleaned = cleaned.replace(secret, REDACTED)
    if binding is not None and callable(getattr(binding, "redact", None)):
        cleaned = binding.redact(cleaned)
    cleaned = _KEY_HEADER_RE.sub(REDACTED, cleaned)
    cleaned = _BEARER_RE.sub(REDACTED, cleaned)
    return cleaned


def _extract_error(value, binding, headers):
    secrets = _secrets(headers)
    data = value.get("data") if isinstance(value.get("data"), dict) else {}
    for candidate in (data, value):
        if not isinstance(candidate, dict):
            continue
        detail = error_detail(candidate, secrets)
        if detail:
            return _redact(detail, binding, headers)
        for field in ("error", "message", "detail"):
            raw = candidate.get(field)
            if isinstance(raw, str) and raw.strip():
                return _redact(sanitize(raw, secrets), binding, headers)
    return ""


def task_id(value):
    """Validate a Magnific task ID (strict ``[A-Za-z0-9_-]{1,160}``)."""
    if not isinstance(value, str) or not _TASK.fullmatch(value):
        raise GenerationError(n_("Magnific returned an invalid task ID"))
    return value


def valid_endpoint(value):
    """Validate that ``value`` is one of ``magnific_models.ENDPOINTS``."""
    if not isinstance(value, str) or value not in magnific_models.ENDPOINTS:
        raise GenerationError(n_("Magnific task uses an unsupported endpoint"))
    return value


def task_record_from(value):
    """Validate a persisted ``magnific_task`` record ``{"task_id", "endpoint"}``."""
    if not isinstance(value, dict):
        raise GenerationError(n_("Saved Magnific task record is invalid"))
    return {"task_id": task_id(value.get("task_id")), "endpoint": valid_endpoint(value.get("endpoint"))}


def validate(model, prompt, options, references):
    """Validate all inputs locally before reading files or sending anything."""
    return magnific_models.validate(model, prompt, options, references)


def _call(binding, url, body=None, method=None, accept=(200, 201), transport=request_bytes):
    """One authenticated JSON request; renews a team token once on UNAUTHENTICATED, never retries submits."""
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")

    def once(headers):
        sent = dict(headers, Accept="application/json", **{"User-Agent": AGENT})
        if payload is not None:
            sent["Content-Type"] = "application/json"
        try:
            data = transport(url, body=payload, headers=sent, service=True, method=method, accept=accept)
        except GatewayRejection:
            raise
        except GenerationError as error:
            safe = _redact(str(error), binding, sent)
            if safe != str(error):
                cleaned = GenerationError(safe)
                if hasattr(error, "status"):
                    cleaned.status = error.status
                raise cleaned from None
            raise
        if not data:
            return {}, sent
        try:
            value = json.loads(data)
        except (ValueError, UnicodeError):
            raise GenerationError(n_("Magnific returned an invalid response")) from None
        if not isinstance(value, dict):
            raise GenerationError(n_("Magnific returned an invalid response"))
        return value, sent

    headers = _headers(binding)
    try:
        return once(headers)
    except GatewayRejection as refused:
        if refused.code != "UNAUTHENTICATED" or not binding.team:
            raise
    return once(_headers(binding, headers))


def _output_url(data):
    generated = data.get("generated")
    if isinstance(generated, list) and generated:
        first = generated[0]
        if isinstance(first, str) and first:
            return first
        if isinstance(first, dict) and isinstance(first.get("url"), str) and first["url"]:
            return first["url"]
    result_url = data.get("result_url")
    return result_url if isinstance(result_url, str) and result_url else None


def _image_suffix(raw):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < 4:
        raise GenerationError(n_("Magnific returned a file that isn't a PNG, JPEG, or WebP image"))
    try:
        return image_type(bytes(raw))
    except ValueError:
        raise GenerationError(n_("Magnific returned a file that isn't a PNG, JPEG, or WebP image")) from None


def generate(binding, model, prompt, options, references, directory, emit, cancel, transport=request_bytes,
             poll_interval=None, timeout=TIMEOUT_SECONDS):
    """Run ONE confirmed Magnific task: encode images, submit once, persist task record, follow, save."""
    refs = list(references or ())
    validate(model, prompt, options, refs)
    if model not in binding.model_ids:
        raise GenerationError(n_("This model is not available on the selected generation connection"))
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Magnific"))
    loaded = fal_video._load_all(refs, transport, cancel=cancel)
    encoded = [base64.b64encode(data).decode("ascii") for data, _mime in loaded]
    endpoint, body = magnific_models.request(model, prompt, options, encoded)
    size = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    limit = MAX_TEAM_BODY if binding.team else MAX_BODY
    if size > limit:
        raise GenerationError(
            n_("These images are too large to send to Magnific together ({size} MB; at most {limit} MB); "
               "use fewer or smaller images"),
            size=f"{size / 2 ** 20:.0f}", limit=f"{limit / 2 ** 20:.0f}",
        )
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Magnific"))
    emit({"status": "submitting"})
    value, headers = _call(binding, binding.url(endpoint), body, transport=transport)
    data = value.get("data") if isinstance(value.get("data"), dict) else {}
    if (value.get("error") or value.get("message")) and not data.get("task_id"):
        detail = _extract_error(value, binding, headers)
        raise GenerationError(n_("Magnific couldn't start this task: {detail}"), detail=detail or "request rejected")
    try:
        tid = task_id(data.get("task_id"))
    except GenerationError:
        raise GenerationError(
            n_("Magnific accepted the request but returned no task ID; check your Freepik dashboard "
               "before trying again")) from None
    record = {"task_id": tid, "endpoint": endpoint}
    emit({"magnific_task": record, "task_id": tid, "status": "queued", "progress": 5})
    return follow(binding, record, directory, emit, cancel, transport, poll_interval, timeout)


def follow(binding, task_record, directory, emit, cancel, transport=request_bytes, poll_interval=None,
           timeout=TIMEOUT_SECONDS, finishing=False):
    """Follow a created Magnific task to its saved image (also the restart resume path with zero re-submit)."""
    record = task_record_from(task_record)
    tid, endpoint = record["task_id"], record["endpoint"]
    poll_interval = fal_video.POLL_SECONDS if poll_interval is None else poll_interval
    deadline = time.monotonic() + timeout
    url = binding.url(f"{endpoint}/{tid}")
    failures, first = 0, True
    emit = fal_video.changes_only(emit)
    while True:
        wait = 0 if first else poll_interval if failures == 0 else min(60, poll_interval * 2 ** failures)
        first = False
        if cancel.wait(wait):
            if cancel.closing or not cancel.remote:
                raise MonitoringPaused("Monitoring paused; the saved Magnific task resumes later")
            finishing = True  # Magnific has no cancel API: a started task finishes, is billed, and is saved.
            cancel.clear()
        if time.monotonic() > deadline:
            raise MonitoringPaused("Magnific is still working on this image; monitoring paused")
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
                raise MonitoringPaused("Magnific can't be reached; monitoring paused") from None
            continue
        failures = 0
        data = value.get("data") if isinstance(value.get("data"), dict) else {}
        status = str(data.get("status") or "").upper()
        if (value.get("error") or value.get("message")) and not status:
            detail = _extract_error(value, binding, headers)
            raise GenerationError(n_("Magnific couldn't read this task: {detail}"), detail=detail or "request rejected")
        if status in {"CREATED", "IN_PROGRESS"}:
            emit({"status": "finishing" if finishing else "queued" if status == "CREATED" else "generating",
                  "progress": 5 if status == "CREATED" else 50})
            continue
        if status == "COMPLETED":
            break
        if status == "FAILED":
            detail = _extract_error(value, binding, headers)
            raise GenerationError(n_("Magnific couldn't complete this task: {detail}"), detail=detail or status)
        raise GenerationError(n_("Magnific returned an unknown task status"))
    emit({"status": "downloading", "progress": 95})
    output_url = _output_url(data)
    if output_url is None:
        raise GenerationError(
            n_("Magnific finished but returned no image; check your Freepik dashboard before trying again"))
    try:
        public_url(output_url)
        raw = transport(output_url, limit=MAX_IMAGE, timeout=180)
    except GenerationError as error:
        unusable = getattr(error, "status", None) in EXPIRED_LINK or not output_url.startswith("https://")
        if unusable:
            raise GenerationError(
                n_("Magnific's image link can't be used; find task {task} in your Freepik dashboard"),
                task=tid) from None
        raise MonitoringPaused("The image couldn't be downloaded yet; monitoring paused") from None
    suffix = _image_suffix(raw)
    filename = f"image-1{suffix}"
    _write(Path(directory), filename, bytes(raw), tid)
    return {"status": "ready", "progress": 100, "files": [filename], "thumbnail": filename}
