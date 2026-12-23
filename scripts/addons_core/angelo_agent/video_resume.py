# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Saved fal videos after a pause or a restart: resume them, or say why not. Main thread; no bpy.

``tick`` runs from ``studio.pump`` (through ``studio_video.tick``) over the library's VIDEO assets that no worker
follows:

* **Resume.** One whose saved state is still at fal (``fal_video.RESUMABLE``, with its ``fal`` handle) is followed
  again once its connection can be bound (AI Providers' key check may still be running at start-up), first after
  ``RESUME_SECONDS`` and then less often (doubling, at most ``RESUME_MAX``), so a pause for an unreachable fal or an
  unread result is retried without hammering it. Only free status and result reads: never a submit. While its fal
  connection is missing the asset says so (``RECONNECT``) and keeps its saved request; a saved request that can't be
  read back fails with the reason.
* **Lost submits.** One left ``submitting`` (Angelo closed while the one billable request was in flight) can't be
  followed: it fails and points at the fal dashboard; one left ``uploading`` had sent nothing billable: stopped.
* **Thumbnails.** A ready one without a picture gets one, once (the caller's ``make_thumbnail``).

One record that can't be handled is skipped and logged; it never stops the pump.
"""

import time

from .fal_video import RESUMABLE
from .ui_text import n_

RESUME_SECONDS = 10.0
RESUME_MAX = 600.0
SUBMIT_LOST = n_("Angelo closed while sending this video to fal, so it may have been queued and billed. "
                 "Check your fal dashboard; nothing was sent again")
UPLOAD_LOST = n_("Angelo closed before this video was sent to fal; nothing was billed")
RECONNECT = n_("Reconnect fal in AI Providers to finish this video; its request is saved")
STOPPED_FOLLOWING = n_("Stopped following this video. fal may still finish and bill it; its request ID is saved")
# The same notices for Seedance on a BytePlus key (byteplus_video): they name where a billed video can be found.
BYTEPLUS = {SUBMIT_LOST: n_("Angelo closed while sending this video to BytePlus, so it may have been queued and billed. "
                            "Check your BytePlus console; nothing was sent again"),
            UPLOAD_LOST: n_("Angelo closed before this video was sent to BytePlus; nothing was billed"),
            RECONNECT: n_("Reconnect BytePlus in AI Providers to finish this video; its task is saved"),
            STOPPED_FOLLOWING: n_("Stopped following this video. BytePlus may still finish and bill it; its task ID is saved")}
ALIBABA = {SUBMIT_LOST: n_("Angelo closed while sending this video to Alibaba Model Studio, so it may have been queued and billed. "
                           "Check your Model Studio console; nothing was sent again"),
           UPLOAD_LOST: n_("Angelo closed before this video was sent to Alibaba Model Studio; nothing was billed"),
           RECONNECT: n_("Reconnect Alibaba Model Studio in AI Providers to finish this video; its task is saved"),
           STOPPED_FOLLOWING: n_("Stopped following this video. Alibaba Model Studio may still finish and bill it; its task ID is saved")}
HIGGSFIELD = {SUBMIT_LOST: n_("Angelo closed while sending this generation to Higgsfield, so it may have been queued and billed. "
                              "Check your Higgsfield dashboard; nothing was sent again"),
              UPLOAD_LOST: n_("Angelo closed before this generation was sent to Higgsfield; nothing was billed"),
              RECONNECT: n_("Reconnect Higgsfield in AI Providers to finish this generation; its request is saved"),
              STOPPED_FOLLOWING: n_("Stopped following this generation. Higgsfield may still finish and bill it; its request ID is saved")}
SCENARIO = {SUBMIT_LOST: n_("Angelo closed while sending this image to Scenario, so it may have been queued and billed. "
                            "Check your Scenario dashboard; nothing was sent again"),
            UPLOAD_LOST: n_("Angelo closed before this image was sent to Scenario; nothing was billed"),
            RECONNECT: n_("Reconnect Scenario in AI Providers to finish this image; its job is saved"),
            STOPPED_FOLLOWING: n_("Stopped following this image. Scenario may still finish and bill it; its job ID is saved")}
MAGNIFIC = {SUBMIT_LOST: n_("Angelo closed while sending this image to Magnific, so it may have been queued and billed. "
                            "Check your Freepik dashboard; nothing was sent again"),
            UPLOAD_LOST: n_("Angelo closed before this image was sent to Magnific; nothing was billed"),
            RECONNECT: n_("Reconnect Magnific in AI Providers to finish this image; its task is saved"),
            STOPPED_FOLLOWING: n_("Stopped following this image. Magnific may still finish and bill it; its task ID is saved")}
KLING = {SUBMIT_LOST: n_("Angelo closed while sending this video to Kling AI, so it may have been queued and billed. "
                         "Check your Kling AI console; nothing was sent again"),
         UPLOAD_LOST: n_("Angelo closed before this video was sent to Kling AI; nothing was billed"),
         RECONNECT: n_("Reconnect Kling AI in AI Providers to finish this video; its task is saved"),
         STOPPED_FOLLOWING: n_("Stopped following this video. Kling AI may still finish and bill it; its task ID is saved")}
# The same notices for a fal 3D model (fal_3d): they name what it is.
MODEL_3D = {SUBMIT_LOST: n_("Angelo closed while sending this 3D model to fal, so it may have been queued and billed. "
                            "Check your fal dashboard; nothing was sent again"),
            UPLOAD_LOST: n_("Angelo closed before this 3D model was sent to fal; nothing was billed"),
            RECONNECT: n_("Reconnect fal in AI Providers to finish this 3D model; its request is saved"),
            STOPPED_FOLLOWING: n_("Stopped following this 3D model. fal may still finish and bill it; its request ID is saved")}
# The same notices for a fal image (fal_image): they name what it is.
IMAGE_FAL = {SUBMIT_LOST: n_("Angelo closed while sending this image to fal, so it may have been queued and billed. "
                             "Check your fal dashboard; nothing was sent again"),
             UPLOAD_LOST: n_("Angelo closed before this image was sent to fal; nothing was billed"),
             RECONNECT: n_("Reconnect fal in AI Providers to finish this image; its request is saved"),
             STOPPED_FOLLOWING: n_("Stopped following this image. fal may still finish and bill it; its request ID is saved")}


# A record that names no provider (no mode, no saved task: studio_state.job_provider): its notices name none either,
# never fal's dashboard by default (Codex r2 SHOULD). Only a lost send can have no saved request.
UNNAMED = {SUBMIT_LOST: n_("Angelo closed while sending this generation, so it may have been queued and billed. "
                           "Check your provider's dashboard; nothing was sent again"),
           UPLOAD_LOST: n_("Angelo closed before this generation was sent; nothing was billed")}


def _notice(asset, message):
    """``message`` naming the asset's own provider and what it makes."""
    from .studio_state import job_provider
    provider = job_provider(asset)
    if provider == "BytePlus":
        return BYTEPLUS[message]
    if provider == "Alibaba Model Studio":
        return ALIBABA[message]
    if provider == "Higgsfield":
        return HIGGSFIELD[message]
    if provider == "Scenario":
        return SCENARIO[message]
    if provider == "Magnific":
        return MAGNIFIC[message]
    if provider == "Kling AI":
        return KLING[message]
    if not provider and message in UNNAMED:
        return UNNAMED[message]
    if asset.get("kind") == "3D":
        return MODEL_3D[message]
    return IMAGE_FAL[message] if asset.get("kind") == "IMAGE" else message
_tried_thumbnails = set()
_next_resume = {}   # Asset id -> (monotonic time of its next resume, attempts so far)


def tick(library, jobs, bind, make_thumbnail):
    """Resume and thumbnail work for the library; True when an asset changed (the caller redraws)."""
    from .studio_service_routes import is_tracked_asset
    changed = False
    for asset in list(library.assets.values()):
        if not is_tracked_asset(asset) or asset["id"] in jobs.active:
            continue
        try:
            changed = _tick_one(library, jobs, bind, asset, make_thumbnail) or changed
        except Exception as error:   # noqa: BLE001 - one bad record never stops the pump that serves every other.
            print("Angelo: Media Studio video", asset.get("id"), "skipped:", type(error).__name__)
    return changed


def _settle(library, record):
    """A final status for a record no worker here follows. Only the record is written: the job's own saved state
    belongs to whichever Angelo runs the job (another instance may be saving its paid request's handle right now), so
    a reload that lays an older saved state over the record re-decides the same way, never billing anything."""
    library.update(record)


def _tick_one(library, jobs, bind, asset, make_thumbnail):
    from . import studio_service_routes as routes
    from .studio_http import GenerationError
    from .studio_state import request_of
    status, identity = asset.get("status"), asset["id"]
    if status in RESUMABLE and asset.get("stopped_request") and asset["stopped_request"] == request_of(asset):
        _settle(library, dict(asset, status="stopped", error=_notice(asset, STOPPED_FOLLOWING)))   # The person's stop.
        return True
    if status == "submitting" or (status in RESUMABLE and not routes.has_resumable_handle(asset)):
        _settle(library, dict(asset, status="failed", error=_notice(asset, SUBMIT_LOST)))
        return True
    if status == "uploading":
        _settle(library, dict(asset, status="stopped", error=_notice(asset, UPLOAD_LOST)))
        return True
    if status == "ready" and asset.get("kind") == "VIDEO" and not asset.get("thumbnail") and identity not in _tried_thumbnails:
        _tried_thumbnails.add(identity)
        return make_thumbnail(library, asset)
    if status not in RESUMABLE:
        _next_resume.pop(identity, None)
        return False
    now = time.monotonic()
    due, attempts = _next_resume.get(identity, (0.0, 0))
    if now < due or len(jobs.active) >= 4:
        return False
    _next_resume[identity] = (now + min(RESUME_MAX, RESUME_SECONDS * 2 ** attempts), attempts + 1)
    try:
        routes.validate_resume_handle(asset)
    except GenerationError as error:
        _settle(library, dict(asset, status="failed", error=str(error)))
        return True
    try:
        binding = bind(asset.get("connection", ""))
        if binding.service != routes.expected_resume_service(asset):
            raise ValueError("not the connection the request was made on")
    except (ValueError, RuntimeError):
        if asset.get("error") != _notice(asset, RECONNECT):
            library.update(dict(asset, error=_notice(asset, RECONNECT)))
            return True
        return False
    from .studio_claims import FollowedElsewhere
    try:   # Under the asset's claim (studio_claims): never a request another Angelo follows, ended or had stopped.
        jobs.resume(dict(asset, error=""), binding)
    except FollowedElsewhere as elsewhere:
        if elsewhere.stopped:
            _settle(library, dict(asset, status="stopped", error=_notice(asset, STOPPED_FOLLOWING),
                                  stopped_request=request_of(asset)))
            return True
        if elsewhere.saved:   # Ended in another Angelo: shown as it ended there (that Angelo wrote the record).
            from .studio_state import _over_record
            library.assets[identity] = _over_record(dict(asset), elsewhere.saved)
            return True
        return False   # Followed there now: looked at again later (``_next_resume``).
    if asset.get("error"):
        library.update(dict(asset, error=""))
    return True


def stop_following(library, asset):
    """Stop on a video or fal 3D model no worker follows (paused, or waiting for its connection): it stops here; fal
    isn't told. The stop is kept for that request in its own file (``StudioLibrary.keep_stop``) and on the record, so
    neither a reload, which lays the job's older saved state over the record, nor another instance's older copy of
    the record resumes it; another request of the same record is not stopped, and a result that still arrives (another
    instance finishing it) is kept and shown (``studio_state._over_record``)."""
    from .studio_service_routes import is_tracked_asset
    from .studio_state import request_of
    request = request_of(asset)
    if is_tracked_asset(asset) and asset.get("status") in RESUMABLE:
        if request:
            library.keep_stop(asset["id"], request)   # First: a stop that can't be kept is reported, not half made.
        _settle(library, dict(asset, status="stopped", error=_notice(asset, STOPPED_FOLLOWING), stopped_request=request))
        _next_resume.pop(asset["id"], None)
