# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Higgsfield video and image models: capability tables, Soul ID validation, and request bodies.

No Blender dependency. Verified against Higgsfield's live API documentation on 2026-12-11
(``https://docs.higgsfield.ai``, ``https://api.higgsfield.ai``; team gateway ``/v1/higgsfield``):

* Video: HappyWan (``alibaba/happy-wan/*``), HappyWan Prime (``alibaba/happy-wan/prime/*``),
  Genjutsu Motion Transfer (``higgsfield/genjutsu/motion-transfer/v1.0``, reference-only, requiring
  one reference video as singular ``video_url`` plus 1..8 reference images as ``image_urls``, no
  ``duration`` field as schema forbids additionalProperties), and Higgsfield DoP Turbo
  (``higgsfield-ai/dop/turbo``, text and first/tail frame modes).
* Image: Soul 2 (``higgsfield-ai/soul/v2/standard``) and Soul Cinema (``higgsfield-ai/soul/cinema``),
  both using ``720p``/``1080p`` resolution and optional ``custom_reference_id`` (Soul ID) character
  consistency (``[A-Za-z0-9_-]{1,128}``).
"""

import re

from .ui_text import n_

SCHEMAS_READ = "2026-12-22"
BASE_URL = "https://api.higgsfield.ai"

TEXT, IMAGE, REFERENCE = "text", "image", "reference"
MODES = (TEXT, IMAGE, REFERENCE)
MAX_PROMPT = 5000
MAX_IMAGE_PROMPT = 16000
_ASPECTS = ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16")
_DOP_ASPECTS = ("16:9", "9:16", "1:1")
_SOUL_ASPECTS = ("1:1", "16:9", "9:16", "4:3", "3:4", "2:3", "3:2")
_SOUL_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _refusal(template, **fields):
    from .refusal_codes import coded
    from .studio_state import StudioValueError
    return coded(StudioValueError(template, **fields), "VALIDATION")


def _happy_wan(name, prefix):
    return {"name": name, "durations": tuple(range(2, 46)), "duration_format": "integer",
            "resolutions": ("480p", "720p", "1080p"), "audio_field": "generate_audio",
            "endpoints": {TEXT: f"{prefix}/text-to-video", IMAGE: f"{prefix}/image-to-video",
                          REFERENCE: f"{prefix}/reference-to-video"},
            "aspects": {TEXT: _ASPECTS, REFERENCE: _ASPECTS}, "frames": ("image_url", "end_image_url"),
            "references": ("image_urls", 8), "reference_videos": ("video_urls", 1),
            "prompt_required": {TEXT: True, IMAGE: True, REFERENCE: True}}


VIDEO_MODELS = {
    "hf-happy-wan": _happy_wan("HappyWan", "alibaba/happy-wan"),
    "hf-happy-wan-prime": _happy_wan("HappyWan Prime", "alibaba/happy-wan/prime"),
    "hf-genjutsu-motion": {
        "name": "Genjutsu Motion Transfer", "durations": tuple(range(4, 31)), "duration_format": "integer",
        "send_duration": False, "resolutions": ("480p", "720p", "1080p"), "audio_field": None,
        "endpoints": {REFERENCE: "higgsfield/genjutsu/motion-transfer/v1.0"},
        "aspects": {}, "frames": None, "references": ("image_urls", 8), "reference_videos": ("video_url", 1),
        "prompt_required": {REFERENCE: False},
    },
    "hf-dop-turbo": {
        "name": "Higgsfield DoP Turbo", "durations": (5, 10), "duration_format": "integer",
        "resolutions": ("720p", "1080p"), "audio_field": None,
        "endpoints": {TEXT: "higgsfield-ai/dop/turbo", IMAGE: "higgsfield-ai/dop/turbo"},
        "aspects": {TEXT: _DOP_ASPECTS}, "frames": ("image_url", "tail_image_url"), "references": None,
        "prompt_required": {TEXT: True, IMAGE: False},
    },
    "hf-kling-4.5-preview": {
        "name": "Kling 4.5 Preview", "durations": tuple(range(3, 46)), "duration_format": "integer",
        "resolutions": ("480p", "1080p"), "audio_field": None,
        "endpoints": {TEXT: "kling-video/v4.5-preview/text-to-video",
                      IMAGE: "kling-video/v4.5-preview/image-to-video"},
        "aspects": {TEXT: _ASPECTS}, "frames": ("image_url", "end_image_url"), "references": None,
        "prompt_required": {TEXT: True, IMAGE: False},
    },
}

IMAGE_MODELS = {
    "hf-soul-2": {"name": "Soul 2 (Soul ID)", "endpoint": "higgsfield-ai/soul/v2/standard",
                  "resolutions": ("720p", "1080p"), "aspects": _SOUL_ASPECTS, "images": 0, "soul_id": True},
    "hf-soul-cinema": {"name": "Soul Cinema", "endpoint": "higgsfield-ai/soul/cinema",
                       "resolutions": ("720p", "1080p"), "aspects": _SOUL_ASPECTS, "images": 0, "soul_id": True},
}

DEFAULT_VIDEO_MODEL = "hf-happy-wan"
DEFAULT_IMAGE_MODEL = "hf-soul-2"
ENDPOINTS = frozenset(
    [ep for spec in VIDEO_MODELS.values() for ep in spec["endpoints"].values()]
    + [spec["endpoint"] for spec in IMAGE_MODELS.values()]
)


def is_video_model(model):
    return model in VIDEO_MODELS


def is_image_model(model):
    return model in IMAGE_MODELS


def all_models():
    """Combined map of every Higgsfield video and image model spec."""
    return {**VIDEO_MODELS, **IMAGE_MODELS}


def clean_soul_id(value):
    """Validate an optional Soul ID character consistency identifier (empty when omitted)."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise _refusal(n_("Enter a valid Soul ID (letters, numbers, hyphens or underscores, up to 128 characters)"))
    cleaned = value.strip()
    if not cleaned:
        return ""
    if not _SOUL_ID_RE.fullmatch(cleaned):
        raise _refusal(n_("Enter a valid Soul ID (letters, numbers, hyphens or underscores, up to 128 characters)"))
    return cleaned


def mode_for(first=False, last=False, references=0, videos=0):
    total_refs = references + videos
    if total_refs and (first or last):
        raise _refusal(n_("Use start/end frames or reference images, not both"))
    if last and not first:
        raise _refusal(n_("Add a first frame before a last frame"))
    return REFERENCE if total_refs else IMAGE if first else TEXT


def video_capabilities(model, mode=TEXT):
    """Capabilities for ``model`` in ``mode``, or ``None`` when that mode is unsupported."""
    entry = VIDEO_MODELS.get(model)
    if entry is None:
        raise _refusal(n_("Choose a supported video model"))
    if mode not in entry["endpoints"]:
        return None
    refs, ref_videos = entry["references"], entry.get("reference_videos")
    return {"durations": entry["durations"], "resolutions": entry["resolutions"],
            "aspects": entry["aspects"].get(mode, ()), "audio": entry["audio_field"] is not None,
            "last_frame": mode == IMAGE and bool(entry["frames"] and entry["frames"][1] is not None),
            "references": refs[1] if refs and mode == REFERENCE else 0,
            "reference_videos": ref_videos[1] if ref_videos and mode == REFERENCE else 0,
            "reference_mode": REFERENCE in entry["endpoints"], "prompt_required": entry["prompt_required"][mode]}


def video_defaults(model, mode=TEXT):
    """Canonical default options for a Higgsfield video model."""
    entry = VIDEO_MODELS.get(model)
    if entry is None:
        raise _refusal(n_("Choose a supported video model"))
    found = video_capabilities(model, mode) or video_capabilities(model, next(iter(entry["endpoints"])))
    durations, resolutions, aspects = found["durations"], found["resolutions"], found["aspects"]
    return {"duration": 5 if 5 in durations else durations[0],
            "resolution": "720p" if "720p" in resolutions else (resolutions[0] if resolutions else ""),
            "aspect": "16:9" if "16:9" in aspects else (aspects[0] if aspects else ""), "audio": False}


def checked_video_options(model, mode, options):
    found = video_capabilities(model, mode)
    if found is None:
        raise _refusal(n_("This model doesn't support that generation mode"))
    merged = dict(video_defaults(model, mode), **{k: v for k, v in (options or {}).items() if v not in (None, "")})
    duration = merged["duration"]
    if type(duration) is not int or duration not in found["durations"]:
        raise _refusal(n_("Choose a length this model supports: {low} to {high} seconds"),
                       low=found["durations"][0], high=found["durations"][-1])
    if found["resolutions"] and merged["resolution"] not in found["resolutions"]:
        raise _refusal(n_("This model doesn't offer that resolution"))
    if found["aspects"] and merged["aspect"] not in found["aspects"]:
        raise _refusal(n_("This model doesn't offer that aspect ratio"))
    if type(merged["audio"]) is not bool:
        raise _refusal(n_("Audio is on or off"))
    return {"duration": duration, "resolution": merged["resolution"] if found["resolutions"] else "",
            "aspect": merged["aspect"] if found["aspects"] else "",
            "audio": merged["audio"] if found["audio"] else False}


def request_video(model, prompt, options, first="", last="", references=(), videos=()):
    """Return ``(endpoint, body)`` for one Higgsfield video generation."""
    entry = VIDEO_MODELS.get(model)
    if entry is None:
        raise _refusal(n_("Choose a supported video model"))
    mode = mode_for(bool(first), bool(last), len(references), len(videos))
    found = video_capabilities(model, mode)
    if found is None:
        if model == "hf-genjutsu-motion":
            raise _refusal(n_("Genjutsu Motion Transfer requires a reference video and 1–8 reference images"))
        raise _refusal(n_("This model can't use reference images; choose another model or use frames"))
    text = (prompt or "").strip()
    if found["prompt_required"] and not text:
        raise _refusal(n_("Describe the shot you want"))
    if len(text) > MAX_PROMPT:
        raise _refusal(n_("Keep the video prompt under {count} characters"), count=f"{MAX_PROMPT:,}")
    if last and not found["last_frame"]:
        raise _refusal(n_("This model can't take a last frame"))
    if len(references) > found["references"]:
        raise _refusal(n_("Use at most {count} reference images with this model"), count=found["references"])
    if len(videos) > found["reference_videos"]:
        if found["reference_videos"] == 0:
            raise _refusal(n_("This model can't use a reference video"))
        raise _refusal(n_("Use at most {count} reference video with this model"), count=found["reference_videos"])
    if model == "hf-genjutsu-motion":
        if not videos:
            raise _refusal(n_("Genjutsu Motion Transfer requires a reference video"))
        if not references:
            raise _refusal(n_("Genjutsu Motion Transfer requires at least one reference image"))
    chosen = checked_video_options(model, mode, options)
    body = {"duration": chosen["duration"]} if entry.get("send_duration", True) else {}
    if text:
        body["prompt"] = text
    if chosen["resolution"]:
        body["resolution"] = chosen["resolution"]
    if chosen["aspect"]:
        body["aspect_ratio"] = chosen["aspect"]
    if entry["audio_field"]:
        body[entry["audio_field"]] = chosen["audio"]
    if mode == IMAGE:
        first_field, last_field = entry["frames"]
        body[first_field] = first
        if last and last_field:
            body[last_field] = last
    elif mode == REFERENCE:
        if references:
            body[entry["references"][0]] = list(references)
        if videos:
            video_field = entry["reference_videos"][0]
            body[video_field] = videos[0] if video_field == "video_url" else list(videos)
    return entry["endpoints"][mode], body


def image_controls(model):
    """Catalog controls for a Higgsfield Soul image model."""
    spec = IMAGE_MODELS.get(model)
    if spec is None:
        raise _refusal(n_("Choose a supported image model"))
    return {"aspect": list(spec["aspects"]), "resolution": list(spec["resolutions"]),
            "references_max": spec["images"], "soul_id": "Optional Soul ID for character consistency"}


def request_image(model, prompt, options, references=()):
    """Return ``(endpoint, body)`` for one Higgsfield Soul image generation."""
    spec = IMAGE_MODELS.get(model)
    if spec is None:
        raise _refusal(n_("Choose a supported image model"))
    text = (prompt or "").strip()
    if not text:
        raise _refusal(n_("Describe what you want to generate"))
    if len(text) > MAX_IMAGE_PROMPT:
        raise _refusal(n_("Keep the prompt under {count} characters"), count=f"{MAX_IMAGE_PROMPT:,}")
    if len(references) > spec["images"]:
        if spec["images"] == 0:
            raise _refusal(n_("This model doesn't take reference images; use Soul ID for character consistency"))
        raise _refusal(n_("Use at most {count} reference images with this model"), count=spec["images"])
    supplied = options or {}
    aspect = supplied.get("aspect") or spec["aspects"][0]
    resolution = supplied.get("resolution") or ("1080p" if "1080p" in spec["resolutions"] else spec["resolutions"][0])
    if aspect not in spec["aspects"]:
        raise _refusal(n_("This model doesn't offer that aspect ratio"))
    if resolution not in spec["resolutions"]:
        raise _refusal(n_("This model doesn't offer that resolution"))
    soul_id = clean_soul_id(supplied.get("custom_reference_id") or supplied.get("soul_id"))
    body = {"prompt": text, "aspect_ratio": aspect, "resolution": resolution}
    if soul_id:
        body["custom_reference_id"] = soul_id
        body["custom_reference_strength"] = 1.0
    if references:
        body["image_urls"] = list(references)
    return spec["endpoint"], body
