# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Media Studio worker routing, resume dispatch, and provider identity helpers. No bpy.

Keeps ``studio_generation``, ``studio_state`` and ``video_resume`` within their 500-line module cap
while dispatching fal, BytePlus ModelArk, Alibaba Model Studio, Higgsfield, Scenario and Magnific jobs.
"""

from .provider_registry import PROVIDER_NAMES, SPECS

ASYNC_IMAGE_MODES = frozenset({"fal_api", "higgsfield_api", "scenario_api", "magnific_api"})
OVER_RECORD_KEYS = frozenset({
    "task_id", "task_route", "preview_task_id", "progress", "status", "error", "files", "thumbnail",
    "fal", "byteplus_task", "alibaba_task", "kling_task", "higgsfield_request", "higgsfield_kind", "scenario_job",
    "magnific_task", "mcp_task", "queue_position",
})


def _scenario_project_id():
    from . import managed_policy
    return managed_policy.current().scenario_project_id or ""


def catalog_extra_models(svc, kind, seen):
    """Signed remote catalog models for ``(svc, kind)`` not already in bundled ``seen`` IDs."""
    from . import model_catalog_feed
    return [dict(id=m.id, name=m.name, description="", efforts=[], images=False, fast_tier=None,
                 context_window=0, default=False, runtime_default_alias=False, kind=m.kind, _catalog=True)
            for m in model_catalog_feed.extra_models_for(svc, kind) if m.id not in seen]


def request_of(record):
    """The saved provider request/task ID for an async media asset or job state, or ""."""
    fal = record.get("fal")
    magnific = record.get("magnific_task")
    mcp = record.get("mcp_task")
    return str(
        (fal.get("request_id") if isinstance(fal, dict) else "")
        or record.get("byteplus_task")
        or record.get("alibaba_task")
        or record.get("kling_task")
        or record.get("higgsfield_request")
        or record.get("scenario_job")
        or (magnific.get("task_id") if isinstance(magnific, dict) else "")
        or (mcp.get("task_id") if isinstance(mcp, dict) else "")
        or ""
    )


def job_provider(asset):
    """A media job's provider display name from its saved task handle or mode, else ""."""
    if asset.get("alibaba_task"):
        return PROVIDER_NAMES["ALIBABA"]
    if asset.get("byteplus_task"):
        return PROVIDER_NAMES["BYTEPLUS"]
    if asset.get("kling_task"):
        return PROVIDER_NAMES["KLING"]
    if asset.get("higgsfield_request"):
        return PROVIDER_NAMES["HIGGSFIELD"]
    if asset.get("scenario_job"):
        return PROVIDER_NAMES["SCENARIO"]
    if asset.get("magnific_task"):
        return PROVIDER_NAMES["MAGNIFIC"]
    mcp = asset.get("mcp_task")
    if isinstance(mcp, dict) and mcp.get("mode") in SPECS:
        return PROVIDER_NAMES.get(SPECS[mcp["mode"]].get("provider"), "")
    if asset.get("mode") in SPECS:
        return PROVIDER_NAMES.get(SPECS[asset["mode"]].get("provider"), "")
    return PROVIDER_NAMES["FAL"] if asset.get("fal") else ""


def validate_service(mode, model, prompt, options, references):
    """Run provider-specific validation for async image/3D services; return False to fall through."""
    if mode == "fal_api":
        from . import fal_3d, fal_image
        if model in fal_image.MODELS:
            fal_image.validate(model, prompt, options, references)
        else:
            fal_3d.validate(model, options, references, prompt)
        return True
    if mode == "higgsfield_api":
        from . import higgsfield_media
        higgsfield_media.validate_image(model, prompt, options, references)
        return True
    if mode == "scenario_api":
        from . import scenario_media
        scenario_media.validate(model, prompt, options, references, project_id=_scenario_project_id())
        return True
    if mode == "magnific_api":
        from . import magnific_media
        magnific_media.validate(model, prompt, options, references)
        return True
    return False


def start_work(asset, binding, options, references, transport):
    """Return a worker callable ``(directory, emit, cancel) -> dict`` for async/MCP services, or None."""
    kind, service = asset["kind"], binding.service
    model, prompt = asset["model_id"], asset["prompt"]
    if getattr(binding, "mcp", False):
        from . import mcp_media
        refs = dict(references) if kind == "VIDEO" and isinstance(references, dict) else list(references or ())
        return lambda d, e, c: mcp_media.generate(binding, kind, model, prompt, dict(options), refs, d, e, c, transport)
    if kind == "IMAGE" and service == "fal_api":
        from . import fal_video
        return lambda d, e, c: fal_video.generate_image(binding, model, prompt, dict(options), list(references), d, e, c, transport)
    if kind == "3D" and service == "fal_api":
        from . import fal_video
        return lambda d, e, c: fal_video.generate_3d(binding, model, dict(options), list(references), d, e, c, transport, prompt=prompt)
    if kind == "VIDEO" and service in {"seedream_api", "model_studio_api", "kling_api"}:
        from . import alibaba_video, byteplus_video, kling_video
        mod = (alibaba_video if service == "model_studio_api"
               else kling_video if service == "kling_api" else byteplus_video)
        return lambda d, e, c: mod.generate(binding, model, prompt, dict(options), dict(references), d, e, c, transport)
    if kind == "VIDEO" and service == "higgsfield_api":
        from . import higgsfield_media
        return lambda d, e, c: higgsfield_media.generate_video(binding, model, prompt, dict(options), dict(references), d, e, c, transport)
    if kind == "IMAGE" and service == "higgsfield_api":
        from . import higgsfield_media
        return lambda d, e, c: higgsfield_media.generate_image(binding, model, prompt, dict(options), list(references), d, e, c, transport)
    if kind == "IMAGE" and service == "scenario_api":
        from . import scenario_media
        pid = _scenario_project_id()
        return lambda d, e, c: scenario_media.generate(binding, model, prompt, dict(options), list(references), d, e, c, transport, project_id=pid)
    if kind == "IMAGE" and service == "magnific_api":
        from . import magnific_media
        return lambda d, e, c: magnific_media.generate(binding, model, prompt, dict(options), list(references), d, e, c, transport)
    if kind == "VIDEO":
        from . import fal_video
        return lambda d, e, c: fal_video.generate(binding, model, prompt, dict(options), dict(references), d, e, c, transport)
    return None


def is_tracked_asset(asset):
    """Whether ``video_resume`` tracks/recovers ``asset`` (any VIDEO, MCP, or async image/3D job)."""
    if asset.get("kind") == "VIDEO":
        return True
    if has_resumable_handle(asset):
        return True
    mode = asset.get("mode")
    if mode in SPECS:
        if SPECS[mode].get("mcp_provider"):
            return True
        mode = SPECS[mode].get("personal", mode)
    return mode in ASYNC_IMAGE_MODES


def has_resumable_handle(asset):
    return bool(
        asset.get("fal") or asset.get("byteplus_task") or asset.get("alibaba_task") or asset.get("kling_task")
        or asset.get("higgsfield_request") or asset.get("scenario_job") or asset.get("magnific_task")
        or asset.get("mcp_task")
    )


def expected_resume_service(asset):
    if isinstance(asset.get("mcp_task"), dict) and asset["mcp_task"].get("mode") in SPECS:
        return SPECS[asset["mcp_task"]["mode"]].get("personal", asset["mcp_task"]["mode"])
    if asset.get("byteplus_task"):
        return "seedream_api"
    if asset.get("alibaba_task"):
        return "model_studio_api"
    if asset.get("kling_task"):
        return "kling_api"
    if asset.get("higgsfield_request"):
        return "higgsfield_api"
    if asset.get("scenario_job"):
        return "scenario_api"
    if asset.get("magnific_task"):
        return "magnific_api"
    return "fal_api"


def validate_resume_handle(asset):
    """Validate an asset's saved provider task handle before attempting a resume."""
    if asset.get("mcp_task"):
        rec = asset["mcp_task"]
        if not isinstance(rec, dict) or not isinstance(rec.get("task_id"), str) or not rec["task_id"]:
            raise ValueError("Saved MCP task record is invalid")
    elif asset.get("byteplus_task"):
        from .byteplus_video import task_id
        task_id(asset["byteplus_task"])
    elif asset.get("alibaba_task"):
        from .alibaba_video import task_id
        task_id(asset["alibaba_task"])
    elif asset.get("kling_task"):
        from .kling_video import task_id
        task_id(asset["kling_task"])
    elif asset.get("higgsfield_request"):
        from .higgsfield_media import request_id
        request_id(asset["higgsfield_request"])
    elif asset.get("scenario_job"):
        from .scenario_media import job_id
        job_id(asset["scenario_job"])
    elif asset.get("magnific_task"):
        from .magnific_media import task_record_from
        task_record_from(asset["magnific_task"])
    else:
        from .fal_queue import handle_from
        handle_from(asset.get("fal"), asset.get("model_id") or None)


def resume_work(asset, binding, transport):
    """Return ``(persisted, work)`` to resume an already-submitted async provider job (never re-submits)."""
    if asset.get("mcp_task"):
        from . import mcp_media
        rec = dict(asset["mcp_task"])
        return ({"mcp_task": rec, "task_id": rec["task_id"]},
                lambda d, e, c: mcp_media.follow(binding, rec, d, e, c, transport))
    if asset.get("byteplus_task") or asset.get("alibaba_task") or asset.get("kling_task"):
        from . import alibaba_video, byteplus_video, kling_video
        if asset.get("alibaba_task"):
            key, mod = "alibaba_task", alibaba_video
        elif asset.get("kling_task"):
            key, mod = "kling_task", kling_video
        else:
            key, mod = "byteplus_task", byteplus_video
        identity = mod.task_id(asset[key])
        extra = {"finishing": asset.get("status") == "finishing"} if key in {"byteplus_task", "kling_task"} else {}
        return ({key: identity, "task_id": identity},
                lambda d, e, c: mod.follow(binding, identity, d, e, c, transport, **extra))
    if asset.get("higgsfield_request"):
        from . import higgsfield_media
        identity = higgsfield_media.request_id(asset["higgsfield_request"])
        kind = str(asset.get("higgsfield_kind") or asset.get("kind") or "VIDEO").upper()
        return ({"higgsfield_request": identity, "higgsfield_kind": kind, "task_id": identity},
                lambda d, e, c: higgsfield_media.follow(binding, identity, d, e, c, transport, kind=kind))
    if asset.get("scenario_job"):
        from . import scenario_media
        jid = scenario_media.job_id(asset["scenario_job"])
        return ({"scenario_job": jid, "task_id": jid},
                lambda d, e, c: scenario_media.follow(binding, jid, d, e, c, transport))
    if asset.get("magnific_task"):
        from . import magnific_media
        record = magnific_media.task_record_from(asset["magnific_task"])
        finishing = asset.get("status") == "finishing"
        return ({"magnific_task": record, "task_id": record["task_id"]},
                lambda d, e, c: magnific_media.follow(binding, record, d, e, c, transport, finishing=finishing))
    from . import fal_queue, fal_video
    handle = fal_queue.handle_from(asset.get("fal"), asset.get("model_id") or None)
    return ({"fal": handle.saved(), "task_id": handle.request_id},
            lambda d, e, c: fal_video.follow(binding, handle, d, e, c, transport, save=fal_video.saver(asset["kind"])))
