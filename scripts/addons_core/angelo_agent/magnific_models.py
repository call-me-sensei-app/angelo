# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Magnific / Freepik image-finishing models: capability table, options, and request builder.

Pure Python; zero Blender dependency. Verified against Freepik's Magnific API reference (2026-12-10):

* Direct BYOK base URL: ``https://api.freepik.com/v1/ai`` with ``x-freepik-api-key: <key>``.
* Team gateway base path: ``/v1/magnific`` with ``Authorization: Bearer <token>``.
* Models: ``magnific-upscale-creative`` (``/image-upscaler``), ``magnific-upscale-precision``
  (``/image-upscaler-precision-v2``), ``magnific-relight`` (``/image-relight``), and
  ``magnific-style-transfer`` (``/image-style-transfer``). Images are raw base64 strings.
"""

from .ui_text import n_

SCHEMAS_READ = "2026-12-10"
BASE_URL = "https://api.freepik.com/v1/ai"
TEAM_GATEWAY_PATH = "/v1/magnific"
AUTH_HEADER = "x-freepik-api-key"
API_HOST = "api.freepik.com"
MAX_PROMPT = 4000

SOURCES = ("VIEWPORT", "RENDER_RESULT", "MATERIAL_TEXTURE", "STUDIO_ASSET")
TARGETS = ("IMAGE_EDITOR", "MATERIAL", "COMPOSITOR", "STUDIO_LIBRARY")

CREATIVE_SCALES = ("2x", "4x", "8x", "16x")
OPTIMIZED_FOR = (
    "standard", "soft_portraits", "hard_portraits", "art_n_illustration",
    "videogame_assets", "nature_n_landscapes", "films_n_photography",
    "3d_renders", "science_fiction_n_horror",
)
PRECISION_FLAVORS = ("sublime", "photo", "photo_denoiser")
RELIGHT_STYLES = (
    "standard", "darker_but_realistic", "clean", "smooth",
    "brighter", "contrasted_n_hdr", "just_composition",
)
STYLE_FLAVORS = (
    "faithful", "gen_z", "psychedelia", "detaily",
    "clear", "donotstyle", "pastel", "futuristic",
)
STYLE_ENGINES = (
    "balanced", "definio", "illusio", "3d_cartoon",
    "colorful_anime", "caricature", "real", "super_real", "softy",
)

MODELS = {
    "magnific-upscale-creative": {
        "name": "Magnific Creative Upscaler", "endpoint": "/image-upscaler",
        "min_images": 1, "max_images": 1, "second_image_field": None,
        "prompt_or_second": False, "prompt_supported": True,
        "defaults": {"scale_factor": "2x", "creativity": 0, "hdr": 0,
                     "resemblance": 0, "fractality": 0, "optimized_for": "3d_renders"},
    },
    "magnific-upscale-precision": {
        "name": "Magnific Precision Upscaler", "endpoint": "/image-upscaler-precision-v2",
        "min_images": 1, "max_images": 1, "second_image_field": None,
        "prompt_or_second": False, "prompt_supported": False,
        "defaults": {"scale_factor": 2, "sharpen": 7, "smart_grain": 7,
                     "ultra_detail": 30, "flavor": "sublime"},
    },
    "magnific-relight": {
        "name": "Magnific Relight", "endpoint": "/image-relight",
        "min_images": 1, "max_images": 2, "second_image_field": "transfer_light_from_reference_image",
        "prompt_or_second": True, "prompt_supported": True,
        "defaults": {"light_transfer_strength": 100, "interpolate_from_original": False,
                     "change_background": True, "style": "standard", "preserve_details": True},
    },
    "magnific-style-transfer": {
        "name": "Magnific Style Transfer", "endpoint": "/image-style-transfer",
        "min_images": 2, "max_images": 2, "second_image_field": "reference_image",
        "prompt_or_second": False, "prompt_supported": True,
        "defaults": {"style_strength": 100, "structure_strength": 50,
                     "is_portrait": False, "flavor": "faithful", "engine": "balanced"},
    },
}

DEFAULT_MODEL = "magnific-upscale-creative"
ENDPOINTS = frozenset(entry["endpoint"] for entry in MODELS.values())


def _refusal(template, **fields):
    from .refusal_codes import coded
    from .studio_state import StudioValueError
    return coded(StudioValueError(template, **fields), "VALIDATION")


def is_magnific_model(model):
    """Whether ``model`` is one of the supported Magnific model IDs."""
    return model in MODELS


def spec(model):
    """Capability entry for ``model``, or raise a validation refusal."""
    if model not in MODELS:
        raise _refusal(n_("Choose a supported Magnific model"))
    return MODELS[model]


def valid_source(value):
    """Validate a Blender capture source identifier."""
    if value not in SOURCES:
        raise _refusal(n_("Choose a supported Magnific source"))
    return value


def valid_target(value):
    """Validate a Blender return-path target identifier."""
    if value not in TARGETS:
        raise _refusal(n_("Choose a supported Magnific target"))
    return value


def _int_opt(options, key, default, low, high):
    value = options.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise _refusal(n_("{field} must be a whole number between {low} and {high}"),
                       field=key, low=low, high=high)
    if not low <= value <= high:
        raise _refusal(n_("{field} must be between {low} and {high}"), field=key, low=low, high=high)
    return value


def _bool_opt(options, key, default):
    value = options.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise _refusal(n_("{field} must be true or false"), field=key)
    return value


def _choice_opt(options, key, default, allowed):
    value = options.get(key)
    if value is None or value == "":
        return default
    if not isinstance(value, str) or value not in allowed:
        raise _refusal(n_("Choose a supported value for {field}"), field=key)
    return value


def checked_options(model, options=None):
    """Validate and return canonical API options for ``model``."""
    spec(model)
    opts = options if isinstance(options, dict) else {}
    if model == "magnific-upscale-creative":
        return {
            "scale_factor": _choice_opt(opts, "scale_factor", "2x", CREATIVE_SCALES),
            "creativity": _int_opt(opts, "creativity", 0, -10, 10),
            "hdr": _int_opt(opts, "hdr", 0, -10, 10),
            "resemblance": _int_opt(opts, "resemblance", 0, -10, 10),
            "fractality": _int_opt(opts, "fractality", 0, -10, 10),
            "optimized_for": _choice_opt(opts, "optimized_for", "3d_renders", OPTIMIZED_FOR),
        }
    if model == "magnific-upscale-precision":
        return {
            "scale_factor": _int_opt(opts, "scale_factor", 2, 2, 16),
            "sharpen": _int_opt(opts, "sharpen", 7, 0, 100),
            "smart_grain": _int_opt(opts, "smart_grain", 7, 0, 100),
            "ultra_detail": _int_opt(opts, "ultra_detail", 30, 0, 100),
            "flavor": _choice_opt(opts, "flavor", "sublime", PRECISION_FLAVORS),
        }
    if model == "magnific-relight":
        return {
            "light_transfer_strength": _int_opt(opts, "light_transfer_strength", 100, 0, 100),
            "interpolate_from_original": _bool_opt(opts, "interpolate_from_original", False),
            "change_background": _bool_opt(opts, "change_background", True),
            "style": _choice_opt(opts, "style", "standard", RELIGHT_STYLES),
            "preserve_details": _bool_opt(opts, "preserve_details", True),
        }
    return {
        "style_strength": _int_opt(opts, "style_strength", 100, 0, 100),
        "structure_strength": _int_opt(opts, "structure_strength", 50, 0, 100),
        "is_portrait": _bool_opt(opts, "is_portrait", False),
        "flavor": _choice_opt(opts, "flavor", "faithful", STYLE_FLAVORS),
        "engine": _choice_opt(opts, "engine", "balanced", STYLE_ENGINES),
    }


def request(model, prompt="", options=None, images=()):
    """Build ``(endpoint, body)`` for one Magnific task. ``images`` are raw base64 strings."""
    info = spec(model)
    imgs = ([images] if images else []) if isinstance(images, (str, bytes)) else [x for x in (images or ()) if x]
    if not imgs:
        raise _refusal(n_("Attach a source image for Magnific"))
    if len(imgs) > info["max_images"]:
        raise _refusal(n_("Use at most {count} images with this Magnific model"), count=info["max_images"])
    if len(imgs) < info["min_images"]:
        raise _refusal(n_("Magnific Style Transfer requires a source image and a style reference image"))
    text = (prompt or "").strip()
    if len(text) > MAX_PROMPT:
        raise _refusal(n_("Keep the prompt under {count} characters"), count=f"{MAX_PROMPT:,}")
    if info["prompt_or_second"] and not text and len(imgs) < 2:
        raise _refusal(n_("Magnific Relight requires either a lighting prompt or a lighting reference image"))
    chosen = checked_options(model, options)
    body = {"image": imgs[0], **chosen}
    if info["second_image_field"] and len(imgs) >= 2:
        body[info["second_image_field"]] = imgs[1]
    if text and info["prompt_supported"]:
        body["prompt"] = text
    return info["endpoint"], body


def validate(model, prompt="", options=None, references=()):
    """Run every local validation before loading files or submitting a paid task."""
    return request(model, prompt, options, ["AAAA" for item in (references or ()) if item])
