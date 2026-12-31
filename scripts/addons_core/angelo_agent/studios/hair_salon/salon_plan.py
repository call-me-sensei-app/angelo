# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Recipe resolution and mesh availability for queued Hair Salon operations (NO_NUMPY_OK)."""

import json

from . import guide_cage_spec as cage
from . import spec
from .presets import get_salon_preset


def compile_recipe(params):
    """Resolve COMPILE once for both PREVIEW and execution. Empty steps retain a preset's steps."""
    recipe = get_salon_preset(params["preset"]) if params.get("preset") else {"base_hair": {}, "anchors": {}, "steps": []}
    for key in ("base_hair", "anchors"):
        recipe[key].update(params.get(key) or {})
    if params.get("steps"):
        recipe["steps"] = list(params["steps"])
    if params.get("guide_cage") is not None or params.get("guide_cage_preset"):
        recipe["guide_cage"] = cage.extract_guide_cage_patch(params) or {"preset": "ANIME_BOB"}
    return recipe


def patch_recipe(recipe, params):
    return spec.patch_salon_recipe(
        recipe, patch_action=params.get("patch_action", "TOGGLE"), step_id=str(params.get("step_id") or ""),
        step=params.get("step"), enabled=params.get("enabled"),
    )


def _root(kind, config, steps, emit_mode="MESH"):
    """A hidden Salon base can still produce independent strands. A guides-only cage never emits meshes."""
    groups = (config or {}).get("groups") or {}
    visible = any((groups.get(gid) or {}).get("visible", True) for gid in cage.GUIDE_CAGE_GROUP_ORDER)
    extra = any(s["enabled"] and s["kind"] in {"braid", "bun", "coil", "topsy_tail"} for s in steps or ())
    emits = kind != "hair_cards_only" and emit_mode != "GUIDES_ONLY"
    return {"kind": kind, "config": config, "steps": steps, "emit_mode": emit_mode, "has_mesh": emits and (visible or extra)}


def _metadata(obj, key):
    if obj is None or key not in obj:
        return None
    data = json.loads(obj[key])
    if not isinstance(data, dict):
        raise ValueError(f"Malformed {key} on '{obj.name}'")
    return data


def dye_targets(obj, scene, owner_label=None):
    """Resolve the live mesh set for both a saved-root preview and the dye operation."""
    if obj.type != "EMPTY":
        return [obj]
    if not obj.children:
        return []
    if cage.HAIR_GUIDE_CAGE_PROP in obj:
        from .guide_cage_tx import owned_children_in_scene
        children = owned_children_in_scene(obj, scene, owner_label)
    else:
        children = (child for child in obj.children if scene is None or scene.objects.get(child.name) == child)
    return [child for child in children if child.type == "MESH" and child.get("angelo_hair_wall")]


def existing_root(obj, scene=None):
    meta = _metadata(obj, cage.HAIR_GUIDE_CAGE_PROP)
    recipe = _metadata(obj, spec.HAIR_SALON_PROP)
    steps = spec.validate_salon_recipe(recipe)["steps"] if recipe is not None else None
    if meta is not None:
        if obj.type != "EMPTY":
            raise ValueError(f"Guide Cage '{obj.name}' must be an Empty")
        state = _root("hair_guide_cage", meta.get("config"), steps, meta.get("emit_mode", "BOTH"))
    else:
        config = (recipe or {}).get("guide_cage")
        if config:
            config, _ = cage.validate_guide_cage_config(config)
        state = _root("hair_salon", config, steps)
    # Saved recipes outlive deleted locks and cards-only publishes. The live object
    # is authoritative until a queued rebuild replaces its geometry.
    if getattr(obj, "type", None) == "EMPTY" and hasattr(obj, "children"):
        state["has_mesh"] = bool(dye_targets(obj, scene))
    return state


def plan_root(params, current):
    """Predict the persisted root after one successful action, independent of the alias used to reach it."""
    op = params["operation"].upper()
    clamp = params.get("clamp_out_of_range", True)
    cards_only = str(params.get("emit_target")).upper() == "HAIR_CARDS"
    emit_mode = str(params.get("emit_mode") or "").upper()
    if emit_mode and emit_mode not in cage.GUIDE_CAGE_EMIT_MODES:
        raise ValueError(f"Unsupported emit_mode {emit_mode!r}")
    if op == "COMPILE":
        recipe = spec.validate_salon_recipe(compile_recipe(params))
        config = recipe.get("guide_cage")
        if config:
            config, _ = cage.validate_guide_cage_config(config, clamp_out_of_range=clamp)
        # Cards-only on an existing root publishes card metadata without replacing geometry or its recipe.
        if cards_only:
            return current or _root("hair_cards_only", config, recipe["steps"])
        if current and current["kind"] == "hair_guide_cage" and config:
            return _root("hair_guide_cage", config, recipe["steps"], emit_mode or "MESH")
        return _root("hair_salon", config, recipe["steps"])

    if op in ("GUIDE_CAGE_BUILD", "GUIDE_CAGE_PATCH"):
        patch = cage.extract_guide_cage_patch(params)
        if op == "GUIDE_CAGE_BUILD":
            config, _ = cage.validate_guide_cage_config(patch, clamp_out_of_range=clamp)
            mode, steps = "BOTH", []
        else:
            config, _ = cage.patch_guide_cage_config(current["config"], patch, clamp_out_of_range=clamp)
            mode, steps = current["emit_mode"], current["steps"]
        recipe = spec.validate_salon_recipe({"steps": params.get("steps", steps), "anchors": params.get("anchors")})
        return _root("hair_guide_cage", config, recipe["steps"], emit_mode or mode)

    if op in ("PATCH_STEP", "BLOW_DRY"):
        if current["steps"] is None:
            raise ValueError(f"{op} requires a hair root compiled by hair_salon_ops")
        steps = current["steps"]
        if op == "PATCH_STEP":
            steps = patch_recipe({"steps": steps}, params)["steps"]
        if current["kind"] == "hair_guide_cage":
            return _root(current["kind"], current["config"], steps, current["emit_mode"])
        if op == "PATCH_STEP" and cards_only:
            return current
        return _root("hair_salon", current["config"], steps)
    return current
