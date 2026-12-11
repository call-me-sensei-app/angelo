# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scenario custom LoRA image generation, model discovery, dry-run CU checks, and job follow/resume. No bpy.

Verified against Scenario's REST API v1 on 2026-12-10:

* ``GET {base}/models`` lists studio-trained LoRAs, optionally scoped by ``projectId``, ``type``, and ``limit``.
* ``POST {base}/generate/custom/{modelId}?dryRun=true`` returns a non-billable compute-unit (CU) estimate.
* ``POST {base}/generate/custom/{modelId}`` submits ONE non-retried generation job returning ``job.jobId``.
* ``GET {base}/jobs/{jobId}`` reports ``QUEUED`` / ``PENDING`` / ``IN_PROGRESS`` / ``RUNNING`` / ``SUCCESS`` /
  ``SUCCEEDED`` / ``FAILED`` / ``CANCELED`` and output ``job.assets[0].url`` (or ``job.metadata.assetIds[0]``,
  resolved via ``GET {base}/assets/{assetId}``).
* Output images are downloaded from the resolved HTTPS CDN URL WITHOUT auth headers, validated for PNG/JPEG/WebP
  magic bytes and safe dimensions, and written atomically as ``image-1.<ext>``.
"""

import base64
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode

from . import fal_video, scenario_models
from .fal_video import STATUS_FAILURES, TERMINAL_READS, TIMEOUT_SECONDS, MonitoringPaused, _load_all, _write
from .provider_errors import error_detail
from .studio_generation import MAX_IMAGE, validated_image
from .studio_http import GatewayRejection, GenerationCancelled, GenerationError, _headers, public_url, request_bytes
from .ui_text import n_

MODELS_ROUTE, JOBS_ROUTE, ASSETS_ROUTE = "/models", "/jobs", "/assets"
MAX_BODY = 60 * 1024 * 1024        # Bound inline base64 img2img request payloads cleanly.
MAX_TEAM_BODY = 30 * 1024 * 1024   # The team gateway's 32 MiB body cap.
EXPIRED_LINK = {401, 403, 404, 410}
_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,160}")
_ASSET_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,160}")
_MODEL_TYPE_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
AGENT = "Angelo-MediaStudio/0.1"


def job_id(value):
    """Validate a Scenario job identifier."""
    if not isinstance(value, str) or not _JOB_ID_RE.fullmatch(value):
        raise GenerationError(n_("Scenario returned an invalid job ID"))
    return value


def _asset_id(value):
    if not isinstance(value, str) or not _ASSET_ID_RE.fullmatch(value):
        raise GenerationError(n_("Scenario returned an invalid asset ID"))
    return value


def _url(binding, route):
    if getattr(binding, "base_url", ""):
        return binding.base_url.rstrip("/") + route
    try:
        return binding.url(route)
    except ValueError:
        if getattr(binding, "team", False):
            raise
        return scenario_models.BASE_URL + route


def _auth_headers(binding, stale=None):
    if getattr(binding, "team", False):
        return _headers(binding, stale)
    raw = getattr(binding, "_credential", None)
    token = raw if raw is not None else _headers(binding, stale).get("Authorization", "")
    try:
        return scenario_models.basic_auth_header(token)
    except ValueError as error:
        raise GenerationError(str(error)) from None


def _redact(text, binding, headers=None):
    return scenario_models.redact_text(text, headers, getattr(binding, "_credential", None), binding)


def _error_text(payload, binding, headers=None):
    secrets = scenario_models.credential_secrets(headers, getattr(binding, "_credential", None))
    detail = error_detail(payload, secrets)
    return _redact(detail, binding, headers) if detail else ""


def _effective_project(binding, project_id=""):
    bound = scenario_models.clean_project_id(getattr(binding, "project_id", "") or "")
    requested = scenario_models.clean_project_id(project_id)
    if bound and requested and bound != requested:
        raise GenerationError(n_("This connection is scoped to Scenario project '{project}'"), project=bound)
    return bound or requested


def _call(binding, url, body=None, method=None, accept=(200, 201), transport=request_bytes):
    """One authenticated JSON call; renews a team token once on UNAUTHENTICATED, never retries submits."""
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
            clean = _redact(str(error), binding, sent)
            if clean != str(error):
                sanitized = GenerationError(clean)
                if hasattr(error, "status"):
                    sanitized.status = error.status
                raise sanitized from None
            raise
        if not data:
            return {}, sent
        try:
            value = json.loads(data)
        except (ValueError, UnicodeError):
            raise GenerationError(n_("Scenario returned an invalid response")) from None
        if not isinstance(value, dict):
            raise GenerationError(n_("Scenario returned an invalid response"))
        return value, sent

    headers = _auth_headers(binding)
    try:
        return once(headers)
    except GatewayRejection as refused:
        if refused.code != "UNAUTHENTICATED" or not getattr(binding, "team", False):
            raise
    return once(_auth_headers(binding, headers))


def _prepare_references(references, transport, cancel=None):
    prepared, to_load = [], []
    for ref in references or ():
        if isinstance(ref, str):
            text = ref.strip()
            if text.startswith("data:image/") and ";base64," in text:
                prepared.append(text)
            else:
                public_url(text)
                prepared.append(text)
        elif isinstance(ref, dict):
            to_load.append(ref)
        else:
            raise GenerationError(n_("Provide a valid reference image file or HTTPS URL"))
    if to_load:
        for data, mime in _load_all(to_load, transport, cancel=cancel):
            prepared.append("data:" + mime + ";base64," + base64.b64encode(data).decode("ascii"))
    return prepared


def _check_body_size(binding, body):
    size = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    limit = MAX_TEAM_BODY if getattr(binding, "team", False) else MAX_BODY
    if size > limit:
        raise GenerationError(
            n_("This image is too large to send to Scenario ({size} MB; at most {limit} MB); use a smaller image"),
            size=f"{size / 2 ** 20:.0f}", limit=f"{limit / 2 ** 20:.0f}",
        )


def list_models(binding, *, project_id="", model_type="", limit=50, transport=request_bytes):
    """Fetch and normalize Scenario studio models/LoRAs, strictly scoped to ``project_id`` when configured."""
    pid = _effective_project(binding, project_id)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("Scenario model list limit must be an integer between 1 and 200")
    mtype = str(model_type or "").strip()
    if mtype and not _MODEL_TYPE_RE.fullmatch(mtype):
        raise ValueError("Enter a valid Scenario model type filter")
    params = ([("projectId", pid)] if pid else []) + ([("type", mtype)] if mtype else []) + [("limit", str(limit))]
    value, headers = _call(binding, _url(binding, f"{MODELS_ROUTE}?{urlencode(params)}"), transport=transport)
    if value.get("error") and "models" not in value:
        detail = _error_text(value, binding, headers)
        raise GenerationError(n_("Scenario couldn't list models: {detail}"), detail=detail or "error")
    raw_models = value.get("models")
    if raw_models is None and isinstance(value.get("data"), dict):
        raw_models = value["data"].get("models")
    if not isinstance(raw_models, list):
        raise GenerationError(n_("Scenario returned an invalid model list"))
    normalized = []
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        try:
            mid = scenario_models.clean_model_id(item.get("id") or item.get("modelId"))
        except ValueError:
            continue
        item_pid = str(item.get("projectId") or item.get("project_id") or "").strip()
        if pid and item_pid and item_pid != pid:
            continue
        training = item.get("training") if isinstance(item.get("training"), dict) else {}
        trigger = item.get("triggerWord") or item.get("trigger_word") or training.get("triggerWord") or ""
        normalized.append({
            "id": mid, "name": str(item.get("name") or item.get("title") or mid).strip(),
            "type": str(item.get("type") or item.get("modelType") or "").strip(),
            "project_id": item_pid or pid, "trigger_word": str(trigger).strip(), "kind": "IMAGE",
        })
    return normalized


def _extract_credits(value):
    job = value.get("job") if isinstance(value.get("job"), dict) else {}
    boxes = [b for b in (value, value.get("cost"), job, job.get("cost")) if isinstance(b, dict)]
    for box in boxes:
        for key in ("credits", "creativeUnits", "computeUnits", "cost", "estimatedCost", "amount", "total"):
            raw = box.get(key)
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                return raw
    return None


def validate(model, prompt, options, references=(), *, project_id=""):
    """Validate all Scenario inputs locally before reading files or contacting Scenario."""
    placeholder = "https://api.cloud.scenario.com/angelo-placeholder.png"
    return scenario_models.request(model, prompt, options, [placeholder] * len(references or ()), project_id=project_id)


def dry_run_cost(binding, model, prompt, options, references=(), *, project_id="", transport=request_bytes):
    """Run a non-billable ``?dryRun=true`` CU estimate for one Scenario custom LoRA request."""
    pid = _effective_project(binding, project_id)
    validate(model, prompt, options, references, project_id=pid)
    prepared = _prepare_references(references, transport)
    endpoint, body = scenario_models.request(model, prompt, options, prepared, project_id=pid)
    _check_body_size(binding, body)
    value, headers = _call(binding, _url(binding, f"{endpoint}?dryRun=true"), body, transport=transport)
    credits = _extract_credits(value)
    if value.get("error") and credits is None:
        detail = _error_text(value, binding, headers)
        raise GenerationError(n_("Scenario couldn't estimate this image: {detail}"), detail=detail or "error")
    return {"credits": credits, "raw": value}


def generate(binding, model, prompt, options, references, directory, emit, cancel, transport=request_bytes, *,
             project_id="", poll_interval=None, timeout=TIMEOUT_SECONDS):
    """Submit ONE non-retried Scenario generation, persist ``scenario_job``, then poll and download the image."""
    pid = _effective_project(binding, project_id)
    validate(model, prompt, options, references, project_id=pid)
    allowed = getattr(binding, "model_ids", ())
    if allowed and model not in allowed and scenario_models.DEFAULT_MODEL not in allowed:
        raise GenerationError(n_("This model is not available on the selected generation connection"))
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Scenario"))
    prepared = _prepare_references(references, transport, cancel=cancel)
    endpoint, body = scenario_models.request(model, prompt, options, prepared, project_id=pid)
    _check_body_size(binding, body)
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Scenario"))
    emit({"status": "submitting"})
    value, headers = _call(binding, _url(binding, endpoint), body, transport=transport)
    job = value.get("job") if isinstance(value.get("job"), dict) else {}
    raw_jid = job.get("jobId") or job.get("id") or value.get("jobId")
    if value.get("error") and not raw_jid:
        detail = _error_text(value, binding, headers)
        raise GenerationError(n_("Scenario couldn't start this image: {detail}"), detail=detail or "error")
    try:
        jid = job_id(raw_jid)
    except GenerationError:
        raise GenerationError(
            n_("Scenario accepted the request but returned no job ID; check your Scenario dashboard before trying again")
        ) from None
    emit({"scenario_job": jid, "task_id": jid, "status": "queued", "progress": 5})
    return follow(binding, jid, directory, emit, cancel, transport=transport, poll_interval=poll_interval, timeout=timeout)


def _progress_pct(job):
    raw = job.get("progress")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return max(5, min(90, int(round(raw * 100)) if 0 < raw <= 1 else int(round(raw))))
    return 50


def _resolve_asset_url(binding, job, transport):
    assets = job.get("assets")
    first = assets[0] if isinstance(assets, list) and assets and isinstance(assets[0], dict) else {}
    if isinstance(first.get("url"), str) and first["url"]:
        return first["url"]
    meta = job.get("metadata") if isinstance(job.get("metadata"), dict) else {}
    asset_ids = meta.get("assetIds") if isinstance(meta.get("assetIds"), list) else job.get("assetIds")
    raw_aid = (asset_ids[0] if isinstance(asset_ids, list) and asset_ids else None) or first.get("id")
    if not raw_aid:
        return None
    aid = _asset_id(raw_aid)
    try:
        value, _headers = _call(binding, _url(binding, f"{ASSETS_ROUTE}/{aid}"), transport=transport)
    except GatewayRejection as refused:
        if refused.code not in {"RATE_LIMITED", "UNAVAILABLE"}:
            raise
        raise MonitoringPaused("Scenario asset metadata couldn't be read yet; monitoring paused") from None
    except GenerationError as error:
        if getattr(error, "status", None) in TERMINAL_READS:
            raise
        raise MonitoringPaused("Scenario asset metadata couldn't be read yet; monitoring paused") from None
    asset = value.get("asset") if isinstance(value.get("asset"), dict) else value
    return asset.get("url") if isinstance(asset.get("url"), str) and asset["url"] else None


def follow(binding, jid, directory, emit, cancel, transport=request_bytes, poll_interval=None, timeout=TIMEOUT_SECONDS):
    """Follow a submitted Scenario job to its saved image (also the restart resume path; zero re-submit)."""
    jid = job_id(jid)
    poll_interval = fal_video.POLL_SECONDS if poll_interval is None else poll_interval
    deadline, url = time.monotonic() + timeout, _url(binding, f"{JOBS_ROUTE}/{jid}")
    failures, finishing, first = 0, False, True
    emit = fal_video.changes_only(emit)
    while True:
        wait = 0 if first else poll_interval if failures == 0 else min(60, poll_interval * 2 ** failures)
        first = False
        if cancel.wait(wait):
            if cancel.closing or not cancel.remote:
                raise MonitoringPaused("Monitoring paused; the saved Scenario job resumes later")
            finishing = True   # Keep following an already-billed Scenario job so the paid image is saved.
            emit({"status": "finishing"})
            cancel.clear()
        if time.monotonic() > deadline:
            raise MonitoringPaused("Scenario is still working on this image; monitoring paused")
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
                raise MonitoringPaused("Scenario can't be reached; monitoring paused") from None
            continue
        failures = 0
        job = value.get("job") if isinstance(value.get("job"), dict) else value
        status = str(job.get("status") or "").upper()
        if value.get("error") and not status:
            detail = _error_text(value, binding, headers)
            raise GenerationError(n_("Scenario couldn't read this job: {detail}"), detail=detail or "error")
        if status in {"QUEUED", "PENDING"}:
            emit({"status": "finishing" if finishing else "queued", "progress": 5})
            continue
        if status in {"IN_PROGRESS", "RUNNING", "WARMING_UP", "FINALIZING"}:
            emit({"status": "finishing" if finishing else "generating", "progress": _progress_pct(job)})
            continue
        if status in {"SUCCESS", "SUCCEEDED"}:
            break
        if status in {"CANCELED", "CANCELLED"}:
            raise GenerationCancelled(n_("Cancelled at Scenario"))
        if status == "FAILED":
            err = job.get("error") or value.get("error") or job.get("errorMessage") or job.get("failureReason") or job.get("message")
            payload = {"error": err} if isinstance(err, dict) else {"error": {"message": err}} if isinstance(err, str) else value
            detail = _error_text(payload, binding, headers)
            raise GenerationError(n_("Scenario couldn't generate this image: {detail}"), detail=detail or status)
        raise GenerationError(n_("Scenario returned an unknown job status"))
    emit({"status": "downloading", "progress": 95})
    asset_url = _resolve_asset_url(binding, job, transport)
    if not isinstance(asset_url, str):
        raise GenerationError(
            n_("Scenario finished but returned no image; check your Scenario dashboard before trying again"))
    try:
        public_url(asset_url)
    except GenerationError:
        raise GenerationError(
            n_("Scenario's image link can't be used; find job {job} in your Scenario dashboard"), job=jid) from None
    try:
        data = (transport(asset_url, limit=MAX_IMAGE, timeout=180, follow_redirects=3)
                if transport is request_bytes else transport(asset_url, limit=MAX_IMAGE, timeout=180))
    except GenerationError as error:
        if getattr(error, "status", None) in EXPIRED_LINK:
            raise GenerationError(
                n_("Scenario's image link can't be used; find job {job} in your Scenario dashboard"), job=jid) from None
        raise MonitoringPaused("The image couldn't be downloaded yet; monitoring paused") from None
    try:
        ext = validated_image(data)
    except (ValueError, GenerationError):
        raise GenerationError(n_("Scenario returned a file that isn't a valid PNG, JPEG, or WebP image")) from None
    filename = f"image-1{ext}"
    _write(Path(directory), filename, data, jid)
    return {"status": "ready", "progress": 100, "files": [filename], "thumbnail": filename}
