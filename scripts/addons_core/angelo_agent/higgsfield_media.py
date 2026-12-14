# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Higgsfield video and image generations, from inputs to saved media. No bpy.

Higgsfield's asynchronous queue API (verified 2026-12-10):

* Submit: ``POST {base}/{endpoint}`` with JSON body and ``Idempotency-Key`` header. Answers
  ``{"status": "queued", "request_id", "status_url", "cancel_url"}``.
* Poll: ``GET {base}/requests/{request_id}/status`` (always built via ``binding.url(...)``, never
  following arbitrary ``status_url`` off-host, so credentials stay pinned to ``api.higgsfield.ai``
  or the team gateway). Statuses: ``queued``, ``in_progress``, ``completed``, ``failed``, ``nsfw``,
  ``canceled``.
* Cancel: ``POST {base}/requests/{request_id}/cancel`` cancels a queued request; 4xx on an
  in-progress request is ignored while ``follow`` keeps polling so billed output is never discarded.
* Output media downloads without credentials (``public_url``) and checks MP4 ``ftyp`` or image magic.
"""

import base64
import json
import re
import time
import uuid

from . import fal_video, higgsfield_models
from .fal_video import (MAX_VIDEO, STATUS_FAILURES, TERMINAL_READS, TIMEOUT_SECONDS, VIDEO_FILE,
                        MonitoringPaused, _load, _write)
from .provider_errors import credential_values, error_detail
from .studio_http import GatewayRejection, GenerationCancelled, GenerationError, _headers, public_url, request_bytes
from .ui_text import n_

REQUESTS_ROUTE = "/requests"
UPLOAD_URL_ROUTE = "/files/generate-upload-url"
MAX_BODY = 60 * 1024 * 1024        # Bounded JSON payload limit for direct Higgsfield calls.
MAX_TEAM_BODY = 30 * 1024 * 1024   # The team gateway's 32 MiB body cap.
EXPIRED_LINK = frozenset({401, 403, 404, 410})
_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,160}")
AGENT = "Angelo-MediaStudio/0.1"


def _secrets(headers):
    """Credential values to redact, including KEY_ID and KEY_SECRET halves of ``Key id:secret``."""
    found = list(credential_values(headers))
    for item in list(found):
        if ":" in item:
            found.extend(part for part in item.split(":") if len(part) >= 6)
    return tuple(dict.fromkeys(found))


def _failure_detail(value, headers):
    """Sanitized failure text without echoing credentials or misreading ``status`` as an error code."""
    secrets = _secrets(headers)
    if value.get("error"):
        return error_detail({"error": value["error"]}, secrets)
    info = {k: value[k] for k in ("code", "type", "message", "detail") if value.get(k)}
    if not info and isinstance(value.get("reason"), str):
        info["message"] = value["reason"]
    return error_detail(info, secrets) if info else ""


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
            raise GenerationError(n_("Higgsfield returned an invalid response")) from None
        if not isinstance(value, dict):
            raise GenerationError(n_("Higgsfield returned an invalid response"))
        return value, sent

    headers = _headers(binding)
    try:
        return once(headers)
    except GatewayRejection as refused:
        if refused.code != "UNAUTHENTICATED" or not binding.team:
            raise
    return once(_headers(binding, headers))


def request_id(value):
    if not isinstance(value, str) or not _REQUEST_ID.fullmatch(value):
        raise GenerationError(n_("Higgsfield returned an invalid request ID"))
    return value


def _direct_url(reference):
    url = reference if isinstance(reference, str) else reference.get("url") if isinstance(reference, dict) else None
    if url:
        public_url(url)
        return url
    return ""


def _upload_media(binding, data, mime, transport):
    """Upload local media via Higgsfield's presigned URL flow (``/files/generate-upload-url`` -> PUT -> ``public_url``)."""
    limit = MAX_TEAM_BODY if binding.team else MAX_BODY
    if len(data) > limit:
        raise GenerationError(
            n_("These inputs are too large to send to Higgsfield together ({size} MB; at most {limit} MB); "
               "use fewer or smaller files"), size=f"{len(data) / 2 ** 20:.0f}", limit=f"{limit / 2 ** 20:.0f}",
        )
    grant, _ = _call(binding, binding.url(UPLOAD_URL_ROUTE), {"content_type": mime},
                     accept=(200, 201), transport=transport)
    up_url, pub_url = grant.get("upload_url"), grant.get("public_url")
    if not (isinstance(up_url, str) and isinstance(pub_url, str)):
        raise GenerationError(n_("Higgsfield returned an invalid response"))
    public_url(up_url)
    public_url(pub_url)
    put_headers = {"Content-Type": mime, "User-Agent": AGENT}
    if isinstance(grant.get("upload_headers"), dict):
        for k, v in grant["upload_headers"].items():
            if isinstance(k, str) and isinstance(v, str) and k.lower() not in {"authorization", "host", "cookie"}:
                put_headers[k] = v
    transport(up_url, body=data, headers=put_headers, service=False, method="PUT", accept=(200, 201, 204), timeout=180)
    return pub_url


def _image_uri(binding, reference, transport):
    direct = _direct_url(reference)
    if direct:
        return direct
    data, mime = _load(reference, transport)
    return _upload_media(binding, data, mime, transport)


def _video_uri(binding, reference, transport):
    direct = _direct_url(reference)
    if direct:
        return direct
    if not isinstance(reference, dict):
        raise GenerationError(n_("A reference video is missing; choose it again"))
    data, mime = fal_video.load_video(reference)
    return _upload_media(binding, data, mime, transport)


def validate_video(model, prompt, options, inputs):
    inputs = inputs or {}
    img, vid = "https://api.higgsfield.ai/angelo-placeholder.png", "https://api.higgsfield.ai/angelo-placeholder.mp4"
    return higgsfield_models.request_video(
        model, prompt, options, img if inputs.get("first") else "", img if inputs.get("last") else "",
        [img] * len(inputs.get("references") or ()), [vid] * len(inputs.get("videos") or ()),
    )


def validate_image(model, prompt, options, references=()):
    return higgsfield_models.request_image(
        model, prompt, options, ["https://api.higgsfield.ai/angelo-placeholder.png"] * len(references or ()),
    )


def cancel_request(binding, identity, transport=request_bytes):
    """Best-effort cancel of a queued request; 4xx on an in-progress or completed request is ignored."""
    try:
        _call(binding, binding.url(f"{REQUESTS_ROUTE}/{request_id(identity)}/cancel"),
              body={}, method="POST", accept=(200, 201, 202, 204), transport=transport)
        return True
    except (GatewayRejection, GenerationError):
        return False


def _preflight(binding, model, cancel):
    if model not in binding.model_ids:
        raise GenerationError(n_("This model is not available on the selected generation connection"))
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Higgsfield"))


def _encode_all(items, loader, cancel):
    out = []
    for item in items or ():
        if cancel.is_set():
            raise GenerationCancelled(n_("Stopped before anything was sent to Higgsfield"))
        out.append(loader(item))
    return out


def _submit(binding, endpoint, body, kind, emit, cancel, transport):
    if endpoint not in higgsfield_models.ENDPOINTS:
        raise GenerationError(n_("Choose a supported Higgsfield model"))
    size, limit = len(json.dumps(body, ensure_ascii=False).encode("utf-8")), MAX_TEAM_BODY if binding.team else MAX_BODY
    if size > limit:
        raise GenerationError(
            n_("These inputs are too large to send to Higgsfield together ({size} MB; at most {limit} MB); "
               "use fewer or smaller files"), size=f"{size / 2 ** 20:.0f}", limit=f"{limit / 2 ** 20:.0f}",
        )
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Higgsfield"))
    emit({"status": "submitting"})
    value, headers = _call(binding, binding.url("/" + endpoint.lstrip("/")), body,
                           extra_headers={"Idempotency-Key": str(uuid.uuid4())},
                           accept=(200, 201, 202), transport=transport)
    raw_id = value.get("request_id")
    if not raw_id and (value.get("error") or value.get("detail") or value.get("message") or value.get("code")):
        detail = _failure_detail(value, headers)
        raise GenerationError(n_("Higgsfield couldn't start this generation: {detail}"),
                              detail=detail or str(value.get("code") or "error"))
    try:
        identity = request_id(raw_id)
    except GenerationError:
        raise GenerationError(
            n_("Higgsfield accepted the request but returned no request ID; check your Higgsfield dashboard "
               "before trying again")) from None
    emit({"higgsfield_request": identity, "higgsfield_kind": kind, "task_id": identity,
          "status": "queued", "progress": 5})
    return identity


def generate_video(binding, model, prompt, options, inputs, directory, emit, cancel, transport=request_bytes,
                   poll_interval=None, timeout=TIMEOUT_SECONDS):
    """Run ONE confirmed Higgsfield video generation. Returns the asset's final fields."""
    inputs = inputs or {}
    validate_video(model, prompt, options, inputs)
    _preflight(binding, model, cancel)
    first = _image_uri(binding, inputs["first"], transport) if inputs.get("first") else ""
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped before anything was sent to Higgsfield"))
    last = _image_uri(binding, inputs["last"], transport) if inputs.get("last") else ""
    references = _encode_all(inputs.get("references"), lambda r: _image_uri(binding, r, transport), cancel)
    videos = _encode_all(inputs.get("videos"), lambda r: _video_uri(binding, r, transport), cancel)
    endpoint, body = higgsfield_models.request_video(model, prompt, options, first, last, references, videos)
    identity = _submit(binding, endpoint, body, "VIDEO", emit, cancel, transport)
    return follow(binding, identity, directory, emit, cancel, transport, poll_interval, timeout, kind="VIDEO")


def generate_image(binding, model, prompt, options, references, directory, emit, cancel, transport=request_bytes,
                   poll_interval=None, timeout=TIMEOUT_SECONDS):
    """Run ONE confirmed Higgsfield Soul image generation. Returns the asset's final fields."""
    references = references or ()
    validate_image(model, prompt, options, references)
    _preflight(binding, model, cancel)
    encoded = _encode_all(references, lambda r: _image_uri(binding, r, transport), cancel)
    endpoint, body = higgsfield_models.request_image(model, prompt, options, encoded)
    identity = _submit(binding, endpoint, body, "IMAGE", emit, cancel, transport)
    return follow(binding, identity, directory, emit, cancel, transport, poll_interval, timeout, kind="IMAGE")


def _extract_video_url(value):
    video = value.get("video")
    if isinstance(video, dict) and isinstance(video.get("url"), str):
        return video["url"]
    output = value.get("output")
    if isinstance(output, dict):
        if isinstance(output.get("video_url"), str):
            return output["video_url"]
        nested = output.get("video")
        if isinstance(nested, dict) and isinstance(nested.get("url"), str):
            return nested["url"]
    videos = value.get("videos")
    if isinstance(videos, list):
        return next((i["url"] for i in videos if isinstance(i, dict) and isinstance(i.get("url"), str)), None)
    return None


def _extract_image_urls(value):
    def _from_list(items):
        return [i["url"] for i in items[:4] if isinstance(i, dict) and isinstance(i.get("url"), str)] \
            if isinstance(items, list) else []
    urls = _from_list(value.get("images"))
    if urls:
        return urls
    image = value.get("image")
    if isinstance(image, dict) and isinstance(image.get("url"), str):
        return [image["url"]]
    output = value.get("output")
    if isinstance(output, dict):
        if isinstance(output.get("image_url"), str):
            return [output["image_url"]]
        return _from_list(output.get("images"))
    return []


def _download_media(url, limit, timeout, identity, transport):
    expired = GenerationError(
        n_("Higgsfield's media link can't be used; find request {request} in your Higgsfield dashboard"),
        request=identity,
    )
    try:
        public_url(url)
    except GenerationError:
        raise expired from None
    try:
        return transport(url, limit=limit, timeout=timeout)
    except GenerationError as error:
        if getattr(error, "status", None) in EXPIRED_LINK:
            raise expired from None
        raise MonitoringPaused("The media couldn't be downloaded yet; monitoring paused") from None


def _save_video(value, directory, identity, transport):
    url = _extract_video_url(value)
    if not isinstance(url, str):
        raise GenerationError(
            n_("Higgsfield finished but returned no video; check your Higgsfield dashboard before trying again"))
    data = _download_media(url, MAX_VIDEO, 600, identity, transport)
    if len(data) < 12 or data[4:8] != b"ftyp":
        raise GenerationError(n_("Higgsfield returned a file that isn't an MP4 video"))
    _write(directory, VIDEO_FILE, data, identity)
    return {"status": "ready", "progress": 100, "files": [VIDEO_FILE], "thumbnail": ""}


def _save_images(value, directory, identity, transport):
    from .studio_generation import MAX_IMAGE, validated_image

    urls = _extract_image_urls(value)[:4]
    if not urls:
        raise GenerationError(
            n_("Higgsfield finished but returned no image; check your Higgsfield dashboard before trying again"))
    by_url = {}
    for url in urls:
        data = _download_media(url, MAX_IMAGE, 180, identity, transport)
        try:
            validated_image(data)
        except ValueError:
            raise GenerationError(n_("Higgsfield returned a file that isn't a supported image")) from None
        by_url[url] = data
    return fal_video.save_image(
        {"images": [{"url": url} for url in urls]}, directory,
        transport=lambda url, **_kw: by_url[url], request=identity,
    )


def follow(binding, identity, directory, emit, cancel, transport=request_bytes, poll_interval=None,
           timeout=TIMEOUT_SECONDS, *, kind="VIDEO"):
    """Follow a submitted Higgsfield request to its saved video or image (also the resume path)."""
    kind = str(kind or "VIDEO").upper()
    if kind not in {"VIDEO", "IMAGE"}:
        raise GenerationError(n_("Unsupported Higgsfield output kind"))
    identity = request_id(identity)
    poll_interval = fal_video.POLL_SECONDS if poll_interval is None else poll_interval
    deadline, url = time.monotonic() + timeout, binding.url(f"{REQUESTS_ROUTE}/{identity}/status")
    failures, asked, first = 0, False, True
    emit = fal_video.changes_only(emit)
    while True:
        wait = 0 if first else poll_interval if failures == 0 else min(60, poll_interval * 2 ** failures)
        first = False
        if cancel.wait(wait):
            if cancel.closing or not cancel.remote:
                raise MonitoringPaused("Monitoring paused; the saved Higgsfield request resumes later")
            if not asked:
                asked = True
                cancel_request(binding, identity, transport)
                emit({"status": "cancelling"})
            cancel.clear()   # Keep following: an in-progress request finishes, is billed, and is saved.
        if time.monotonic() > deadline:
            raise MonitoringPaused("Higgsfield is still working on this request; monitoring paused")
        try:
            value, headers = _call(binding, url, accept=(200, 202), transport=transport)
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
                raise MonitoringPaused("Higgsfield can't be reached; monitoring paused") from None
            continue
        failures = 0
        status = str(value.get("status") or "").strip().lower()
        if status in {"queued", "in_progress"}:
            emit({"status": "cancelling" if asked else "queued" if status == "queued" else "generating",
                  "progress": 5 if status == "queued" else 50})
            continue
        if status == "completed":
            break
        if status in {"canceled", "cancelled"}:
            raise GenerationCancelled(n_("Cancelled at Higgsfield"))
        if status == "nsfw":
            detail = _failure_detail(value, headers)
            raise GenerationError(
                n_("Higgsfield blocked this output under its safety filter: {detail}") if detail
                else n_("Higgsfield blocked this output under its safety filter"), **({"detail": detail} if detail else {}))
        if status == "failed":
            detail = _failure_detail(value, headers)
            raise GenerationError(n_("Higgsfield couldn't complete this generation: {detail}"), detail=detail or status)
        raise GenerationError(n_("Higgsfield returned an unknown request status"))
    emit({"status": "downloading", "progress": 95})
    return _save_images(value, directory, identity, transport) if kind == "IMAGE" else _save_video(value, directory, identity, transport)
