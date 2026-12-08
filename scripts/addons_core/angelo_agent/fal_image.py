# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""fal's image models on the fal connection (Seedream 5.5, 5.0 Pro, 5.0 Flash). No Blender dependency.

The fal connection serves video (``fal_models``), 3D (``fal_3d``) and image (here) under one queue API
(``fal_queue``): its registry entry lists each model with its own kind (``provider_registry.model_kind``), so these
appear in Media Studio's Image tab beside BytePlus ModelArk, OpenAI and Google Gemini and work everywhere an image
model can (``angelo_studio_generate``, Generation Flows' Generate Image steps, AI render).

Every row was read from ``https://fal.ai/models/<endpoint>/llms.txt`` on ``SCHEMAS_READ``:

* ``bytedance/seedream/v5.5/{text-to-image,edit}``: 921,600 to 8,294,400 pixels (1K/2K/4K, max 3840x2160), optional
  ``background`` (``auto``/``opaque``/``transparent``, transparent requires ``output_format="png"``), up to 10
  reference ``image_urls`` (Studio caps references at 4).
* ``bytedance/seedream/v5/pro/{text-to-image,edit}``: 921,600 to 4,624,220 pixels (1K/2K), up to 10 reference
  ``image_urls``.
* ``bytedance/seedream/v5/flash/{text-to-image,edit}``: 921,600 to 4,624,220 pixels (1K/2K), up to 10 reference
  ``image_urls``.
"""

import math

from .ui_text import n_

SCHEMAS_READ = "2026-12-03"
MAX_PROMPT = 16000
MAX_SIDE = 8192   # Matches studio_generation.validated_image() decoder bound so billed results are never discarded.
_ASPECTS = ("1:1", "16:9", "9:16", "4:3", "3:4")
_EXTRA_ASPECTS = frozenset({"21:9", "2:3", "3:2", "4:5", "5:4"})
_PRESET_PIXELS = {"1K": 1024 ** 2, "2K": 2048 ** 2, "4K": 8294400}

MODELS = {
    "seedream-5.5": {
        "name": "Seedream 5.5", "app": "bytedance/seedream",
        "text": "bytedance/seedream/v5.5/text-to-image", "edit": "bytedance/seedream/v5.5/edit",
        "resolutions": ("1K", "2K", "4K"), "min_pixels": 921600, "max_pixels": 8294400,
        "background": ("auto", "opaque", "transparent"), "images": 4,
    },
    "seedream-5.0-pro": {
        "name": "Seedream 5.0 Pro", "app": "bytedance/seedream",
        "text": "bytedance/seedream/v5/pro/text-to-image", "edit": "bytedance/seedream/v5/pro/edit",
        "resolutions": ("1K", "2K"), "min_pixels": 921600, "max_pixels": 4624220,
        "background": (), "images": 4,
    },
    "seedream-5.0-flash": {
        "name": "Seedream 5.0 Flash", "app": "bytedance/seedream",
        "text": "bytedance/seedream/v5/flash/text-to-image", "edit": "bytedance/seedream/v5/flash/edit",
        "resolutions": ("1K", "2K"), "min_pixels": 921600, "max_pixels": 4624220,
        "background": (), "images": 4,
    },
}
APPS = frozenset(spec["app"] for spec in MODELS.values())
ENDPOINTS = frozenset(spec[key] for spec in MODELS.values() for key in ("text", "edit") if spec[key])


def _refusal(template, **fields):
    from .studio_state import StudioValueError
    from .refusal_codes import coded
    return coded(StudioValueError(template, **fields), "VALIDATION")


def _spec(model):
    if model not in MODELS:
        raise _refusal(n_("Choose a supported image model"))
    return MODELS[model]


def app_of(endpoint):
    """The (owner/app) whose request URLs fal returns for ``endpoint`` (an admitted endpoint id only)."""
    if endpoint not in ENDPOINTS:
        raise _refusal(n_("Choose a supported image model"))
    return next(spec["app"] for spec in MODELS.values() if endpoint in (spec["text"], spec["edit"]))


def controls(model):
    """The agent catalog's controls for a fal image model (``studio_controls.capabilities``)."""
    spec = _spec(model)
    result = {"aspect": list(_ASPECTS), "resolution": list(spec["resolutions"]),
              "size": f"Optional WIDTHxHEIGHT; multiples of 16, max {MAX_SIDE} px per side, "
                      f"{spec['min_pixels']:,}–{spec['max_pixels']:,} pixels",
              "references_max": spec["images"]}
    if spec["background"]:
        result["background"] = list(spec["background"])
    return result


def dimensions(model, aspect="1:1", resolution="2K", override=""):
    """``(width, height)`` within ``model``'s documented pixel and aspect-ratio bounds."""
    spec = _spec(model)
    override = (override or "").strip()
    if override:
        pieces = override.lower().split("x")
        if len(pieces) != 2 or not all(p.isdecimal() for p in pieces):
            raise _refusal(n_("Use an output size such as 1536x1024"))
        w, h = map(int, pieces)
    else:
        if resolution not in spec["resolutions"]:
            raise _refusal(n_("This model doesn't offer that resolution"))
        if aspect not in _ASPECTS and aspect not in _EXTRA_ASPECTS:
            raise _refusal(n_("This model doesn't offer that aspect ratio"))
        a, b = map(int, aspect.split(":"))
        target = min(_PRESET_PIXELS[resolution], spec["max_pixels"])
        w = max(16, round(math.sqrt(target * a / b) / 16) * 16)
        h = max(16, round(math.sqrt(target * b / a) / 16) * 16)
        while w * h > spec["max_pixels"]:
            if w >= h:
                w -= 16
            else:
                h -= 16
        while w * h < spec["min_pixels"]:
            if w <= h:
                w += 16
            else:
                h += 16
    if min(w, h) < 16 or w % 16 or h % 16 or not (1 / 16 <= w / h <= 16):
        raise _refusal(n_("Dimensions must be multiples of 16 with an aspect ratio between 1:16 and 16:1"))
    if max(w, h) > MAX_SIDE:
        raise _refusal(n_("Image dimensions are invalid or too large (8192 px / 64 megapixels maximum)"))
    if not spec["min_pixels"] <= w * h <= spec["max_pixels"]:
        raise _refusal(n_("Image size must contain {minimum}–{maximum} pixels for this model"),
                       minimum=f"{spec['min_pixels']:,}", maximum=f"{spec['max_pixels']:,}")
    return w, h


def checked_options(model, options):
    """Canonical image options checked against ``model``'s documented limits."""
    spec = _spec(model)
    aspect = options.get("aspect") or "1:1"
    resolution = options.get("resolution") or "2K"
    size = options.get("size") or ""
    dimensions(model, aspect, resolution, size)
    chosen = {"aspect": aspect, "resolution": resolution, "size": size}
    if spec["background"]:
        background = options.get("background") or "auto"
        if background not in spec["background"]:
            raise _refusal(n_("This model doesn't offer that background setting"))
        chosen["background"] = background
    return chosen


def request(model, prompt, options, images=()):
    """The fal endpoint id and input body for one image generation or edit. ``images`` are uploaded HTTPS URLs."""
    spec = _spec(model)
    text = (prompt or "").strip()
    if not text:
        raise _refusal(n_("Describe what you want to generate"))
    if len(text) > MAX_PROMPT:
        raise _refusal(n_("Keep the prompt under {count} characters"), count=f"{MAX_PROMPT:,}")
    if len(images) > spec["images"]:
        raise _refusal(n_("Use at most {count} reference images with this model"), count=spec["images"])
    chosen = checked_options(model, options)
    width, height = dimensions(model, chosen["aspect"], chosen["resolution"], chosen["size"])
    body = {"prompt": text, "image_size": {"width": width, "height": height},
            "num_images": 1, "output_format": "png", "watermark": False}
    if spec["background"] and chosen.get("background"):
        body["background"] = chosen["background"]
    if images:
        body["image_urls"] = list(images)
        return spec["edit"], body
    return spec["text"], body


def validate(model, prompt, options, references=()):
    """Every refusal ``generate_image`` could make before uploading or billing anything."""
    return request(model, prompt, options, ["https://fal.media/angelo-placeholder.png"] * len(references))


def price(model, options, references=0):
    """Estimated USD for one fal image generation or edit, or None when options are out of range."""
    if model not in MODELS or references < 0 or references > MODELS[model]["images"]:
        return None
    try:
        w, h = dimensions(model, options.get("aspect") or "1:1", options.get("resolution") or "2K",
                          options.get("size") or "")
    except ValueError:
        return None
    pixels = w * h
    if model == "seedream-5.5":
        base = 0.03 if pixels <= 2601123 else 0.0525 if pixels <= 4624220 else 0.1185
        return round(base + 0.012 * references, 4) if references else base
    if model == "seedream-5.0-pro":
        base = 0.0675 if pixels <= 1536 * 1536 else 0.135
        return round(base + 0.0045 * max(0, references - 1), 4) if references > 1 else base
    return 0.027
