# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Studio controls each generation model takes (``angelo_studio_catalog``) and the checked options of one request.

Shared by the agent (``studio_agent``), Generation Flows and the Studio editor; no Blender dependency. A video model's
controls are its fal or BytePlus capability table (``studio_agent_video``); a fal 3D model's are ``fal_3d``'s.
"""

from .provider_registry import GEMINI_IMAGE_CONTROLS, SEEDREAM_IMAGE_CONTROLS, SPECS, service_mode
from .studio_agent_video import kind_of, video_capabilities
from .studio_state import ASPECTS
from .refusal_codes import coded


def capabilities(mode, model=""):
    mode = service_mode(mode) if mode in SPECS else mode
    kind = kind_of(mode, model)
    if kind == "VIDEO":
        return video_capabilities(mode, model)
    if mode == "fal_api":
        if kind == "IMAGE":
            from .fal_image import controls
            return controls(model)
        from .fal_3d import controls
        return controls(model)
    if mode == "higgsfield_api":
        from .higgsfield_models import image_controls
        return image_controls(model)
    if mode == "scenario_api":
        from . import scenario_models
        info = scenario_models.MODELS[scenario_models.DEFAULT_MODEL]
        return {"aspect": list(info["aspects"]), "resolution": list(info["resolutions"]), "references_max": 1,
                "scenario_model_id": "Optional Scenario model ID", "loras": "Optional up to 5 LoRAs (id:weight)",
                "project_id": "Optional Scenario project ID", "negative_prompt": "Optional negative prompt",
                "guidance": "Optional guidance scale (1.0–20.0)", "steps": "Optional inference steps (1–60)",
                "seed": "Optional non-negative integer seed", "strength": "Optional img2img strength (0.05–1.0)"}
    if mode == "magnific_api":
        from . import magnific_models
        info = magnific_models.spec(model)
        out = {"references_min": info["min_images"], "references_max": info["max_images"]}
        out.update({k: list(v) if isinstance(v, tuple) else v for k, v in info["defaults"].items()})
        if model == "magnific-upscale-creative":
            out["scale_factor"] = list(magnific_models.CREATIVE_SCALES)
            out["optimized_for"] = list(magnific_models.OPTIMIZED_FOR)
        elif model == "magnific-upscale-precision":
            out["flavor"] = list(magnific_models.PRECISION_FLAVORS)
        elif model == "magnific-relight":
            out["style"] = list(magnific_models.RELIGHT_STYLES)
        elif model == "magnific-style-transfer":
            out["flavor"] = list(magnific_models.STYLE_FLAVORS)
            out["engine"] = list(magnific_models.STYLE_ENGINES)
        return out
    if mode in {"tripo_api", "meshy_api"}:
        return {"polycount": {"minimum": 48 if mode == "tripo_api" else 100,
            "maximum": ((50000 if model.startswith("P2-") else 1500000) if mode == "tripo_api"
                        else 15000 if model.startswith("meshy-t3") else 300000)},
            "texture": [False, True], "references_max": 1}
    resolutions = (list(SEEDREAM_IMAGE_CONTROLS[model]["resolution"])
                   if mode == "seedream_api" and model in SEEDREAM_IMAGE_CONTROLS
                   else ["2K", "4K"] if mode == "seedream_api" else ["1K", "2K", "4K"])
    controls = {"aspect": list(ASPECTS), "resolution": resolutions, "references_max": 4}
    if mode == "gemini_images_api" and model in GEMINI_IMAGE_CONTROLS:
        # Studio's offered values, limited to what this exact model documents.
        documented = GEMINI_IMAGE_CONTROLS[model]
        controls.update(aspect=[a for a in controls["aspect"] if a in documented["aspect"]],
                        resolution=[r for r in controls["resolution"] if r in documented["resolution"]])
    if mode == "openai_images_api":
        controls.update(quality=["auto", "low", "medium", "high"], background=["auto", "opaque", "transparent"],
                        size="Optional WIDTHxHEIGHT; multiples of 16, max 3840 px, 655360–8294400 pixels, ratio <= 3:1")
    return controls


def generation_options(mode, model, supplied):
    mode = service_mode(mode) if mode in SPECS else mode
    controls = capabilities(mode, model)
    if set(supplied) - (set(controls) - {"references_max", "references_min"}):
        raise coded(ValueError("This model does not support the requested Studio controls; inspect the catalog"),
                    "VALIDATION")
    kind = kind_of(mode, model)
    defaults = {"polycount": 10000, "texture": True} if kind == "3D" else {"aspect": "1:1", "resolution": "2K"}
    if mode == "openai_images_api":
        defaults.update(quality="auto", background="auto", size="")
    elif mode == "fal_api" and kind == "IMAGE":
        defaults["size"] = ""
        if "background" in controls:
            defaults["background"] = "auto"
    elif mode == "higgsfield_api" and kind == "IMAGE":
        defaults = {"aspect": "1:1", "resolution": "1080p", "soul_id": ""}
    elif mode == "scenario_api":
        defaults = {"aspect": "1:1", "resolution": "1K"}
    elif mode == "magnific_api":
        from . import magnific_models
        defaults = dict(magnific_models.spec(model)["defaults"])
    options = dict(defaults, **supplied)
    for key, value in options.items():
        constraint = controls[key]
        if isinstance(constraint, list) and value not in constraint:
            raise coded(ValueError("This provider does not support that " + key), "VALIDATION")
    return options
