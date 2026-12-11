# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Provider-specific Media Studio image settings (Higgsfield, Scenario, Magnific) and Scenario model discovery.

Pure-Python importable (no top-level ``bpy``) so host unit tests exercise option collection,
validation, prompt optionality, and popup handling directly.
"""

import queue
import threading

from . import display_text, magnific_models, scenario_models, studio_state, thread_start
from .ui_text import iface_, n_

_scenario_events = queue.Queue()
_scenario_loading = set()

SCALE_CHOICES = ("2x", "4x", "8x", "16x")
CREATIVE_OPT_LABELS = {
    "standard": n_("Standard"), "soft_portraits": n_("Soft portraits"), "hard_portraits": n_("Hard portraits"),
    "art_n_illustration": n_("Art & illustration"), "videogame_assets": n_("Video game assets"),
    "nature_n_landscapes": n_("Nature & landscapes"), "films_n_photography": n_("Films & photography"),
    "3d_renders": n_("3D renders"), "science_fiction_n_horror": n_("Sci-Fi & horror"),
}
PRECISION_FLAVOR_LABELS = {"sublime": n_("Sublime"), "photo": n_("Photo"), "photo_denoiser": n_("Photo denoiser")}
RELIGHT_STYLE_LABELS = {
    "standard": n_("Standard"), "darker_but_realistic": n_("Darker realistic"), "clean": n_("Clean"),
    "smooth": n_("Smooth"), "brighter": n_("Brighter"), "contrasted_n_hdr": n_("Contrasted HDR"),
    "just_composition": n_("Composition only"),
}
STYLE_FLAVOR_LABELS = {
    "faithful": n_("Faithful"), "gen_z": n_("Gen Z"), "psychedelia": n_("Psychedelia"),
    "detaily": n_("Detailed"), "clear": n_("Clear"), "donotstyle": n_("Preserve style"),
    "pastel": n_("Pastel"), "futuristic": n_("Futuristic"),
}
STYLE_ENGINE_LABELS = {
    "balanced": n_("Balanced"), "definio": n_("Definio"), "illusio": n_("Illusio"),
    "3d_cartoon": n_("3D cartoon"), "colorful_anime": n_("Colorful anime"), "caricature": n_("Caricature"),
    "real": n_("Real"), "super_real": n_("Super real"), "softy": n_("Softy"),
}

_MAGNIFIC_POPUPS = {
    "mg_scale_factor": (n_("Scale factor"), SCALE_CHOICES, {s: s for s in SCALE_CHOICES}, False),
    "mg_optimized_for": (n_("Optimized for"), magnific_models.OPTIMIZED_FOR, CREATIVE_OPT_LABELS, True),
    "mg_flavor": (n_("Flavor"), magnific_models.PRECISION_FLAVORS, PRECISION_FLAVOR_LABELS, True),
    "mg_style_flavor": (n_("Style flavor"), magnific_models.STYLE_FLAVORS, STYLE_FLAVOR_LABELS, True),
    "mg_style": (n_("Lighting style"), magnific_models.RELIGHT_STYLES, RELIGHT_STYLE_LABELS, True),
    "mg_engine": (n_("Engine"), magnific_models.STYLE_ENGINES, STYLE_ENGINE_LABELS, True),
}
_TOGGLE_KEYS = frozenset({"mg_change_bg", "mg_preserve_details", "mg_is_portrait"})
_SIZE_OVERRIDE_MODES = frozenset({"openai_images_api", "seedream_api", "fal_api"})


def defaults():
    """Default state keys owned by provider-specific image controls."""
    return {
        "hf_soul_id": "", "sc_model_id": "", "sc_loras": "", "sc_negative_prompt": "",
        "sc_models_cache": [], "sc_models_loading": False,
        "mg_scale_factor": "2x", "mg_optimized_for": "3d_renders", "mg_flavor": "sublime",
        "mg_style_flavor": "faithful", "mg_style": "standard", "mg_engine": "balanced",
        "mg_creativity": "0", "mg_hdr": "0", "mg_resemblance": "0", "mg_fractality": "0",
        "mg_sharpen": "7", "mg_smart_grain": "7", "mg_ultra_detail": "30",
        "mg_light_strength": "100", "mg_style_strength": "100", "mg_structure_strength": "50",
        "mg_change_bg": True, "mg_preserve_details": True, "mg_is_portrait": False,
    }


def prompt_optional(state, model):
    """Whether ``model`` can run without text in Media Studio's Prompt box (e.g. Magnific finishing)."""
    return bool(model and model.get("mode") == "magnific_api" and state.get("references"))


def _parse_int(raw, default, label_key):
    text = str(raw if raw is not None else "").strip()
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        raise studio_state.StudioValueError(n_("Enter a whole number for {field}"), field=label_key) from None


def collect_options(state, model):
    """Build the validated option dictionary sent to ``validate_generation`` and ``start_job``."""
    mode = (model or {}).get("mode", "")
    model_id = (model or {}).get("id", "")
    if mode == "higgsfield_api" and state.get("kind") == "IMAGE":
        out = {"aspect": state.get("aspect", "1:1"), "resolution": state.get("resolution", "2K")}
        if soul := str(state.get("hf_soul_id", "")).strip():
            out["soul_id"] = soul
        return out
    if mode == "scenario_api":
        out = {"aspect": state.get("aspect", "1:1"), "resolution": state.get("resolution", "1K")}
        if mid := str(state.get("sc_model_id", "")).strip():
            out["scenario_model_id"] = mid
        if loras := str(state.get("sc_loras", "")).strip():
            out["loras"] = loras
        if neg := str(state.get("sc_negative_prompt", "")).strip():
            out["negative_prompt"] = neg
        return out
    if mode == "magnific_api":
        if model_id == "magnific-upscale-creative":
            return {
                "scale_factor": state.get("mg_scale_factor", "2x"),
                "optimized_for": state.get("mg_optimized_for", "3d_renders"),
                "creativity": _parse_int(state.get("mg_creativity"), 0, "creativity"),
                "hdr": _parse_int(state.get("mg_hdr"), 0, "hdr"),
                "resemblance": _parse_int(state.get("mg_resemblance"), 0, "resemblance"),
                "fractality": _parse_int(state.get("mg_fractality"), 0, "fractality"),
            }
        if model_id == "magnific-upscale-precision":
            raw_scale = str(state.get("mg_scale_factor", "2x")).lower().rstrip("x")
            return {
                "scale_factor": _parse_int(raw_scale, 2, "scale_factor"),
                "flavor": state.get("mg_flavor", "sublime"),
                "sharpen": _parse_int(state.get("mg_sharpen"), 7, "sharpen"),
                "smart_grain": _parse_int(state.get("mg_smart_grain"), 7, "smart_grain"),
                "ultra_detail": _parse_int(state.get("mg_ultra_detail"), 30, "ultra_detail"),
            }
        if model_id == "magnific-relight":
            return {
                "style": state.get("mg_style", "standard"),
                "light_transfer_strength": _parse_int(state.get("mg_light_strength"), 100, "light_transfer_strength"),
                "change_background": bool(state.get("mg_change_bg", True)),
                "preserve_details": bool(state.get("mg_preserve_details", True)),
            }
        return {
            "flavor": state.get("mg_style_flavor", "faithful"),
            "engine": state.get("mg_engine", "balanced"),
            "style_strength": _parse_int(state.get("mg_style_strength"), 100, "style_strength"),
            "structure_strength": _parse_int(state.get("mg_structure_strength"), 50, "structure_strength"),
            "is_portrait": bool(state.get("mg_is_portrait", False)),
        }
    return {k: state[k] for k in ("aspect", "resolution", "quality", "background", "size", "polycount", "texture")
            if k in state}


def _choice_label(key, value):
    _title, _choices, labels, translate = _MAGNIFIC_POPUPS[key]
    raw = labels.get(value, str(value))
    return iface_(raw) if translate else raw


def _draw_magnific_settings(state, model, px, cw, top):
    from .studio_draw import button, field, label, paragraph
    model_id = model["id"]
    hint = (iface_("Attach 2 references: source image first, style reference second.")
            if model_id == "magnific-style-transfer" else
            iface_("Attach 1 source image plus a lighting prompt or 2nd lighting reference.")
            if model_id == "magnific-relight" else
            iface_("Attach 1 source image to upscale."))
    top -= 22
    top -= paragraph(hint, px, top, cw, 11, max_rows=3) - 12
    if model_id == "magnific-upscale-creative":
        for key, heading_text in (("mg_scale_factor", n_("Scale factor")), ("mg_optimized_for", n_("Optimized for"))):
            top -= 29
            label(iface_(heading_text), px, top)
            top -= 39
            button(state, (px, top, cw, 32), _choice_label(key, state[key]), "sp_mg_popup", key)
        for key, heading_text, ph in (("mg_creativity", n_("Creativity (-10 to 10)"), "0"),
                                      ("mg_hdr", n_("HDR (-10 to 10)"), "0"),
                                      ("mg_resemblance", n_("Resemblance (-10 to 10)"), "0"),
                                      ("mg_fractality", n_("Fractality (-10 to 10)"), "0")):
            top -= 29
            label(iface_(heading_text), px, top)
            top -= 38
            field(state, (px, top, cw, 30), key, ph)
    elif model_id == "magnific-upscale-precision":
        for key, heading_text in (("mg_scale_factor", n_("Scale factor")), ("mg_flavor", n_("Flavor"))):
            top -= 29
            label(iface_(heading_text), px, top)
            top -= 39
            button(state, (px, top, cw, 32), _choice_label(key, state[key]), "sp_mg_popup", key)
        for key, heading_text, ph in (("mg_sharpen", n_("Sharpen (0 to 100)"), "7"),
                                      ("mg_smart_grain", n_("Smart grain (0 to 100)"), "7"),
                                      ("mg_ultra_detail", n_("Ultra detail (0 to 100)"), "30")):
            top -= 29
            label(iface_(heading_text), px, top)
            top -= 38
            field(state, (px, top, cw, 30), key, ph)
    elif model_id == "magnific-relight":
        top -= 29
        label(iface_("Lighting style"), px, top)
        top -= 39
        button(state, (px, top, cw, 32), _choice_label("mg_style", state["mg_style"]), "sp_mg_popup", "mg_style")
        top -= 29
        label(iface_("Light transfer strength (0 to 100)"), px, top)
        top -= 38
        field(state, (px, top, cw, 30), "mg_light_strength", "100")
        top -= 40
        button(state, (px, top, cw, 32),
               iface_("Change background · On") if state["mg_change_bg"] else iface_("Change background · Off"),
               "sp_mg_toggle", "mg_change_bg", active=state["mg_change_bg"])
        top -= 38
        button(state, (px, top, cw, 32),
               iface_("Preserve details · On") if state["mg_preserve_details"] else iface_("Preserve details · Off"),
               "sp_mg_toggle", "mg_preserve_details", active=state["mg_preserve_details"])
    else:
        for key, heading_text in (("mg_style_flavor", n_("Style flavor")), ("mg_engine", n_("Engine"))):
            top -= 29
            label(iface_(heading_text), px, top)
            top -= 39
            button(state, (px, top, cw, 32), _choice_label(key, state[key]), "sp_mg_popup", key)
        for key, heading_text, ph in (("mg_style_strength", n_("Style strength (0 to 100)"), "100"),
                                      ("mg_structure_strength", n_("Structure strength (0 to 100)"), "50")):
            top -= 29
            label(iface_(heading_text), px, top)
            top -= 38
            field(state, (px, top, cw, 30), key, ph)
        top -= 40
        button(state, (px, top, cw, 32),
               iface_("Portrait mode · On") if state["mg_is_portrait"] else iface_("Portrait mode · Off"),
               "sp_mg_toggle", "mg_is_portrait", active=state["mg_is_portrait"])
    top -= 42
    button(state, (px, top, cw, 32), iface_("Finish Viewport / Render…"), "sp_mg_finish",
           enabled=bool(model.get("ready")), size=11)
    return top


def draw_image_settings(state, model, px, cw, top):
    """Draw the Image tab's Settings section (standard image controls + Higgsfield/Scenario/Magnific)."""
    from .studio_controls import capabilities
    from .studio_draw import button, field, label
    from .studio_state import ASPECTS, OPTION_LABELS
    mode = model["mode"] if model else ""
    if mode == "magnific_api":
        return _draw_magnific_settings(state, model, px, cw, top)
    top -= 28
    label(iface_("Aspect ratio"), px, top)
    top -= 37
    cell = (cw - 24) / 5
    for index, ratio in enumerate(ASPECTS):
        button(state, (px + index * (cell + 6), top, cell, 30), ratio, "aspect", ratio,
               active=state["aspect"] == ratio, size=11)
    top -= 29
    label(iface_("Resolution"), px, top)
    top -= 37
    ctrl = capabilities(mode, model["id"]) if model and mode else {}
    sizes = ("1K", "2K") if mode == "openai_images_api" else tuple(ctrl.get("resolution", ("1K", "2K", "4K")))
    if state["resolution"] not in sizes:
        state["resolution"] = sizes[0]
    for index, resolution in enumerate(sizes):
        button(state, (px + index * 55, top, 49, 30), resolution, "resolution", resolution,
               active=state["resolution"] == resolution, size=11)
    if mode in _SIZE_OVERRIDE_MODES:
        top -= 29
        label(iface_("Output size override"), px, top)
        top -= 40
        field(state, (px, top, cw, 32), "size", iface_("Preset, or 1536x1024"))
    if mode == "openai_images_api":
        top -= 29
        label(iface_("Quality"), px, top)
        top -= 39
        button(state, (px, top, cw, 32), iface_(OPTION_LABELS.get(state["quality"], state["quality"])), "quality")
    if "background" in ctrl:
        top -= 29
        label(iface_("Background"), px, top)
        top -= 39
        bg = state["background"]
        button(state, (px, top, cw, 32),
               iface_(OPTION_LABELS.get(bg, bg), "Angelo" if bg == "transparent" else None), "background")
    if mode == "higgsfield_api":
        top -= 29
        label(iface_("Soul ID (optional)"), px, top)
        top -= 39
        field(state, (px, top, cw, 32), "hf_soul_id", iface_("Character consistency Soul ID"))
    elif mode == "scenario_api":
        top -= 29
        label(iface_("Scenario model / LoRA ID"), px, top)
        top -= 39
        field(state, (px, top, cw, 32), "sc_model_id", iface_("Model ID or load from Scenario"))
        top -= 38
        loading = bool(state.get("sc_models_loading"))
        button(state, (px, top, cw, 30),
               iface_("Loading Studio Models…") if loading else iface_("Load Studio Models"),
               "sp_sc_load", enabled=bool(model and model.get("ready") and not loading), size=11)
        cached = state.get("sc_models_cache") or []
        if cached:
            top -= 36
            button(state, (px, top, cw, 30),
                   iface_("Pick loaded model ({count})", count=len(cached)), "sp_sc_pick", size=11)
        top -= 29
        label(iface_("LoRAs (id:weight, comma-separated)"), px, top)
        top -= 39
        field(state, (px, top, cw, 32), "sc_loras", iface_("lora_1:0.8, lora_2:0.6"))
        top -= 29
        label(iface_("Negative prompt (optional)"), px, top)
        top -= 39
        field(state, (px, top, cw, 32), "sc_negative_prompt", iface_("What to avoid…"))
    return top


def _load_scenario_models(context, state):
    from . import managed_policy, scenario_media, studio, ui
    model = studio.selected(state)
    if not model or model.get("mode") != "scenario_api" or not model.get("ready"):
        state["notice"] = n_("Connect a Scenario account in AI Providers first")
        return
    pointer = str(context.area.session_uid)
    if pointer in _scenario_loading:
        return
    try:
        binding = ui.generation_binding(model["connection"])
    except ValueError as error:
        state["notice"] = display_text.describe_error(error)
        return
    project_id = managed_policy.current().scenario_project_id or ""
    _scenario_loading.add(pointer)
    state["sc_models_loading"] = True

    def run():
        try:
            if getattr(binding, "mcp", False):
                from . import mcp_media
                models = mcp_media.list_scenario_models(binding, project_id=project_id)
            else:
                models = scenario_media.list_models(binding, project_id=project_id)
            _scenario_events.put((pointer, {"models": models}))
        except Exception as error:
            _scenario_events.put((pointer, {"error": display_text.describe_error(error, redact=binding.redact)}))

    thread_start.start(
        threading.Thread(target=run, daemon=True, name="AngeloScenarioModels"),
        lambda: (_scenario_loading.discard(pointer),
                 _scenario_events.put((pointer, {"error": n_("Couldn't start Scenario model refresh")}))),
    )


def click(context, state, action, value, rect):
    """Handle ``sp_*`` actions from ``studio.click``; return True if handled."""
    if action == "sp_mg_toggle" and value in _TOGGLE_KEYS:
        state[value] = not bool(state.get(value))
        return True
    if action == "sp_mg_popup" and value in _MAGNIFIC_POPUPS:
        title, choices, labels, translate = _MAGNIFIC_POPUPS[value]
        entries = [{"label": labels.get(c, str(c)), "value": c, "selected": state.get(value) == c, "ui": translate}
                   for c in choices]
        state["field_focus"] = None
        state["popover"] = {"action": "sp_" + value, "kind": state["kind"], "title": title,
                            "entries": entries, "anchor": (rect[0], rect[1] + rect[3]), "scroll": 0}
        return True
    if action == "sp_mg_finish":
        import bpy
        from . import studio
        model = studio.selected(state)
        model_id = model["id"] if model and model.get("mode") == "magnific_api" else magnific_models.DEFAULT_MODEL
        state["field_focus"] = None
        bpy.ops.angelo.magnific_finish('INVOKE_DEFAULT', model=model_id)
        return True
    if action == "sp_sc_load":
        _load_scenario_models(context, state)
        return True
    if action == "sp_sc_pick":
        cached = state.get("sc_models_cache") or []
        entries = [{"label": item["name"],
                    "description": (iface_("{id} · trigger: {word}", id=item["id"], word=item["trigger_word"])
                                    if item.get("trigger_word") else item["id"]),
                    "value": item["id"], "selected": state.get("sc_model_id") == item["id"]}
                   for item in cached]
        state["field_focus"] = None
        state["popover"] = {"action": "sp_sc_pick", "kind": state["kind"], "title": n_("Scenario models"),
                            "entries": entries, "anchor": (rect[0], rect[1] + rect[3]), "scroll": 0}
        return True
    return False


def choose(state, action, choice):
    """Apply a ``sp_*`` popover choice from ``studio_input``; return True if handled."""
    if action == "sp_sc_pick":
        state["sc_model_id"] = str(choice)
        picked = next((m for m in (state.get("sc_models_cache") or ()) if m["id"] == choice), None)
        trigger = picked.get("trigger_word") if picked else ""
        if trigger and trigger.lower() not in state.get("prompt", "").lower():
            state["notice"] = iface_("Selected {name}. Trigger word: {word}", name=picked["name"], word=trigger)
        return True
    key = action.removeprefix("sp_")
    if key in _MAGNIFIC_POPUPS:
        state[key] = choice
        return True
    return False


def drain_events(views):
    """Main-thread drain of Scenario model discovery results into Media Studio views."""
    changed = False
    while not _scenario_events.empty():
        pointer, payload = _scenario_events.get_nowait()
        _scenario_loading.discard(pointer)
        state = views.get(int(pointer)) if str(pointer).isdigit() else None
        if not state:
            continue
        state["sc_models_loading"] = False
        if "models" in payload:
            models = payload["models"]
            state["sc_models_cache"] = models
            state["notice"] = (iface_("Loaded {count} Scenario studio models.", count=len(models))
                               if models else n_("No Scenario studio models found in this workspace."))
        elif payload.get("error"):
            state["notice"] = payload["error"]
        changed = True
    return changed


def tick(views, lib):
    """Pump hook called from ``studio.pump``: drains Scenario model results and Magnific deliveries."""
    from . import magnific_run
    changed = drain_events(views)
    return magnific_run.tick(lib) or changed
