# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Kling AI video models on a direct Kling API key: capability table and request bodies. No Blender dependency.

Verified against Kling AI's official API documentation on 2026-12-22
(``https://kling.ai/document-api/api/video/4-5-preview/``, base ``https://api-singapore.klingai.com``;
team gateway ``/v1/kling``):

* Auth: ``Authorization: Bearer <API_KEY>`` (new unified API Key from ``https://kling.ai/dev/api-key``;
  legacy AccessKey/SecretKey JWT signing is not accepted by Kling 4.5 endpoints).
* Kling 4.5 Preview (``kling-4.5-preview``):
  - Text-to-video: ``POST /text-to-video/kling-4.5-preview`` with ``prompt``, ``settings``
    (``duration`` 3..45 integer, ``resolution`` ``480p`` Draft Mode or ``1080p``, ``aspect_ratio``),
    and ``options.watermark_info.enabled = false``.
  - Image-to-video: ``POST /image-to-video/kling-4.5-preview`` with ``contents`` items
    (``prompt``, ``first_frame``, optional ``last_frame``), ``settings`` (``duration``, ``resolution``;
    aspect follows the frame), and ``options.watermark_info.enabled = false``.
  - Native audio is always included; there is no audio toggle parameter.
  - Frames accept public HTTPS URLs or raw Base64 strings (NO ``data:image/...;base64,`` prefix),
    PNG/JPEG only, up to 30 MB per image.
"""

from .ui_text import n_

SCHEMAS_READ = "2026-12-22"
BASE_URL = "https://api-singapore.klingai.com"

TEXT, IMAGE, REFERENCE = "text", "image", "reference"
MODES = (TEXT, IMAGE)
MAX_PROMPT = 5000   # Matches fal_models.MAX_PROMPT; Kling allows up to 52,000 English / 22,000 non-English chars.
_ASPECTS = ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16")

MODELS = {
    "kling-4.5-preview": {
        "name": "Kling 4.5 Preview",
        "durations": tuple(range(3, 46)),
        "duration_format": "integer",
        "resolutions": ("480p", "1080p"),
        "audio_field": None,
        "endpoints": {
            TEXT: "/text-to-video/kling-4.5-preview",
            IMAGE: "/image-to-video/kling-4.5-preview",
        },
        "aspects": {TEXT: _ASPECTS},
        "frames": ("first_frame", "last_frame"),
        "references": None,
        "prompt_required": {TEXT: True, IMAGE: True},
    },
}
DEFAULT_MODEL = "kling-4.5-preview"
ENDPOINTS = frozenset(ep for spec in MODELS.values() for ep in spec["endpoints"].values())


def _refusal(template, **fields):
    from .refusal_codes import coded
    from .studio_state import StudioValueError
    return coded(StudioValueError(template, **fields), "VALIDATION")


def request(model, prompt, options, first="", last="", references=(), videos=()):
    """Return ``(route, body)`` for one Kling AI direct generation. Inputs are public HTTPS URLs or raw Base64."""
    from . import fal_models
    entry = MODELS.get(model)
    if entry is None:
        raise _refusal(n_("Choose a supported video model"))
    if videos:
        raise _refusal(n_("This model can't use a reference video"))
    mode = fal_models.mode_for(bool(first), bool(last), len(references))
    found = fal_models.capabilities(model, mode)
    if found is None:
        raise _refusal(n_("This model can't use reference images; choose another model or use frames"))
    text = (prompt or "").strip()
    if found["prompt_required"] and not text:
        raise _refusal(n_("Describe the shot you want"))
    if len(text) > MAX_PROMPT:
        raise _refusal(n_("Keep the video prompt under {count} characters"), count=f"{MAX_PROMPT:,}")
    if last and not found["last_frame"]:
        raise _refusal(n_("This model can't take a last frame"))
    chosen = fal_models.checked_options(model, mode, options or {})
    settings = {"duration": chosen["duration"], "resolution": chosen["resolution"]}
    if mode == TEXT and chosen["aspect"]:
        settings["aspect_ratio"] = chosen["aspect"]
    base_options = {"watermark_info": {"enabled": False}}
    if mode == IMAGE:
        contents = [{"type": "prompt", "text": text}]
        contents.append({"type": "first_frame", "url": first, "id": "image_1"})
        if last:
            contents.append({"type": "last_frame", "url": last, "id": "image_2"})
        body = {"contents": contents, "settings": settings, "options": base_options}
    else:
        body = {"prompt": text, "settings": settings, "options": base_options}
    return entry["endpoints"][mode], body
