# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed JSON schema & NO_NUMPY_OK recipe validation/patching for ``hair_salon_ops`` (Entry #5)."""

import copy

from .guide_cage_spec import (
    GLOBAL_BOUNDS, GROUP_BOUNDS, GROUP_COUNT_BOUNDS, GUIDE_CAGE_EMIT_MODES,
    GUIDE_CAGE_GROUP_ORDER, GUIDE_CAGE_PRESET_NAMES, GUIDE_CAGE_PROFILES, canonical_group_id,
)

HAIR_SALON_PROP = "angelo_hair_salon_v1"

HAIR_SALON_OPERATIONS = (
    "INSPECT", "LIST_PRESETS", "COMPILE", "PATCH_STEP", "ZONE_DYE", "BLOW_DRY",
    "GUIDE_CAGE_INSPECT", "GUIDE_CAGE_BUILD", "GUIDE_CAGE_PATCH", "GUIDE_CAGE_RENDER_4VIEW",
)

HAIR_SALON_READ_ONLY_OPS = frozenset({"INSPECT", "LIST_PRESETS", "GUIDE_CAGE_INSPECT"})

SALON_STEP_KINDS = ("partition", "cut", "tie", "braid", "topsy_tail", "bun", "coil", "loosen", "ornament")
SALON_ZONES = ("all", "bangs", "forehead", "crown", "top", "left", "right", "side_L", "side_R", "back", "nape", "inner")
DYE_ZONES = ("WHOLE", "INNER", "TIPS", "STREAKS", "RESET")
SALON_TARGETS = ("STYLIZED_HAIR", "HAIR_CARDS", "BOTH")
DEFAULT_BASE_HAIR = {
    "length_hu": 1.35, "density": 24, "strand_width_mm": 18.0, "thickness_mm": 5.5,
    "samples_v": 18, "part_az_deg": 0.0, "profile": "CRESCENT", "seed": 7,
}

DEFAULT_ANCHORS = {
    "high_pony": {"az": 180.0, "el": 48.0, "offset_hu": 0.06, "radius_hu": 0.065},
    "low_pony": {"az": 180.0, "el": -12.0, "offset_hu": 0.06, "radius_hu": 0.072},
    "half_up": {"az": 180.0, "el": 34.0, "offset_hu": 0.055, "radius_hu": 0.060},
    "twin_L": {"az": 242.0, "el": 22.0, "offset_hu": 0.06, "radius_hu": 0.058},
    "twin_R": {"az": 118.0, "el": 22.0, "offset_hu": 0.06, "radius_hu": 0.058},
    "crown_top": {"az": 180.0, "el": 68.0, "offset_hu": 0.055, "radius_hu": 0.075},
}

_NUM_BOUNDED = {"type": "number", "minimum": -10000.0, "maximum": 10000.0}
_SCALAR_OR_VEC = {"oneOf": [{"type": "string"}, _NUM_BOUNDED, {"type": "boolean"}, {"type": "array", "items": _NUM_BOUNDED, "minItems": 0, "maxItems": 16}]}
_STEP_SCHEMA = {"type": "object", "additionalProperties": _SCALAR_OR_VEC}
_ANCHOR_SCHEMA = {"type": "object", "additionalProperties": _NUM_BOUNDED}
_BASE_HAIR_SCHEMA = {"type": "object", "additionalProperties": _SCALAR_OR_VEC}
_GLOBAL_SCHEMA_PROPS = {k: {"type": "number", "minimum": float(lo), "maximum": float(hi)} for k, (lo, hi, _df, _u) in GLOBAL_BOUNDS.items()}
_GROUP_SCHEMA_PROPS = {
    "visible": {"type": "boolean"}, "count": {"type": "integer", "minimum": int(GROUP_COUNT_BOUNDS[0]), "maximum": int(GROUP_COUNT_BOUNDS[1])},
    **{k: {"type": "number", "minimum": float(lo), "maximum": float(hi)} for k, (lo, hi, _df, _u) in GROUP_BOUNDS.items()},
}

HAIR_SALON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["operation"],
    "properties": {
        "operation": {"type": "string", "enum": list(HAIR_SALON_OPERATIONS)},
        "target": {"type": "string", "description": "Existing hair/guide-cage root name (pass head_object for head mesh)."},
        "head_object": {"type": "string", "description": "Head mesh name for cranial HU chart and evaluated BVH clearance."},
        "alias": {"type": "string", "description": "Optional $alias binding for the created/patched hair root in a multi-op program."},
        "emit_target": {"type": "string", "enum": list(SALON_TARGETS)},
        "preset": {"type": "string", "description": "Curated starter salon preset name."},
        "base_hair": _BASE_HAIR_SCHEMA,
        "anchors": {"type": "object", "additionalProperties": _ANCHOR_SCHEMA},
        "steps": {"type": "array", "items": _STEP_SCHEMA, "minItems": 0, "maxItems": 32},
        "patch_action": {"type": "string", "enum": ["ADD", "UPDATE", "TOGGLE", "REMOVE", "UNTIE", "UNTIE_ALL"]},
        "step_id": {"type": "string"},
        "step": _STEP_SCHEMA,
        "enabled": {"type": "boolean"},
        "generate_rig": {"type": "boolean"},
        "dye_zone": {"type": "string", "enum": list(DYE_ZONES)},
        "dye_rgb": {"type": "array", "items": {"type": "number", "minimum": 0.0, "maximum": 1.0}, "minItems": 3, "maxItems": 3},
        "bleach_stage": {"type": "integer", "minimum": 0, "maximum": 3},
        "dye_strength": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "tip_fraction": {"type": "number", "minimum": 0.05, "maximum": 0.85},
        "streak_count": {"type": "integer", "minimum": 1, "maximum": 24},
        "airflow_dir": {"type": "array", "items": _NUM_BOUNDED, "minItems": 3, "maxItems": 3},
        "airflow_origin": {"type": "array", "items": _NUM_BOUNDED, "minItems": 3, "maxItems": 3},
        "airflow_radius": {"type": "number", "minimum": 0.02, "maximum": 2.0},
        "airflow_strength": {"type": "number", "minimum": 0.0, "maximum": 2.0},
        "root_name": {"type": "string"},
        "guide_cage": {
            "type": "object", "additionalProperties": False,
            "description": "Coupled 6-group guide cage bounded globals & per-group overrides.",
            "properties": {
                "preset": {"type": "string", "enum": list(GUIDE_CAGE_PRESET_NAMES)},
                "baseline_preset": {"type": "string", "enum": list(GUIDE_CAGE_PRESET_NAMES)},
                "auto_overlap_order": {"type": "boolean"}, "show_roots": {"type": "boolean"}, "overlay_baseline": {"type": "boolean"},
                "samples_v": {"type": "integer", "minimum": 10, "maximum": 36},
                "profile": {"type": "string", "enum": list(GUIDE_CAGE_PROFILES)},
                **_GLOBAL_SCHEMA_PROPS,
                "globals": {"type": "object", "additionalProperties": False, "properties": _GLOBAL_SCHEMA_PROPS},
                "groups": {"type": "object", "additionalProperties": {"type": "object", "additionalProperties": False, "properties": _GROUP_SCHEMA_PROPS}},
                "group_visibility": {"type": "object", "additionalProperties": {"type": "boolean"}},
                "reset_to_baseline": {"type": "boolean"},
            },
        },
        "guide_cage_preset": {"type": "string", "enum": list(GUIDE_CAGE_PRESET_NAMES)},
        "emit_mode": {"type": "string", "enum": list(GUIDE_CAGE_EMIT_MODES)},
        "auto_overlap_order": {"type": "boolean"}, "show_roots": {"type": "boolean"}, "overlay_baseline": {"type": "boolean"},
        "group_visibility": {"type": "object", "properties": {gid: {"type": "boolean"} for gid in GUIDE_CAGE_GROUP_ORDER}, "additionalProperties": {"type": "boolean"}},
        "reset_to_baseline": {"type": "boolean"},
        "clamp_out_of_range": {"type": "boolean"},
        "use_group_colors": {"type": "boolean"},
        "output_path": {"type": "string", "maxLength": 512},
        "resolution": {"type": "integer", "minimum": 256, "maximum": 2048},
        "show_head": {"type": "boolean"},
    },
}

HAIR_SALON_SCHEMAS = {"hair_salon_ops": HAIR_SALON_SCHEMA}
HAIR_SALON_SCENE_KINDS = frozenset({"hair_salon_ops"})
HAIR_SALON_MUTATIONS = {"hair_salon_ops": ("scene", "object", "mesh", "materials", "armature")}
HAIR_SALON_GEOMETRY_KEEPS = frozenset()
HAIR_SALON_NOTES = {
    "hair_salon_ops": (
        "Composable virtual hairdressing compiler (partition/cut/tie/braid/topsy_tail/bun/loosen/ornament/untie) "
        "+ Coupled 6-Group Hair Guide Cage (GUIDE_CAGE_INSPECT/BUILD/PATCH/RENDER_4VIEW: Bangs/Sideburns/Side L1-L2/"
        "Back L1-L2 with bounded mm/% coupling & auto overlap-order solver) + Zone Dye & Blow-Dry."
    ),
}


def validate_salon_recipe(recipe):
    """Validate and normalize a composable hairdressing recipe (pure stdlib, NO_NUMPY_OK)."""
    if not isinstance(recipe, dict):
        raise ValueError("Salon recipe must be a dict")
    base = dict(DEFAULT_BASE_HAIR)
    raw_base = recipe.get("base_hair") or {}
    if not isinstance(raw_base, dict):
        raise ValueError("base_hair must be a dict")
    base.update(raw_base)
    base.update({
        "length_hu": max(0.2, min(4.0, float(base["length_hu"]))), "density": max(6, min(96, int(base["density"]))),
        "strand_width_mm": max(3.0, min(80.0, float(base["strand_width_mm"]))), "thickness_mm": max(1.0, min(30.0, float(base["thickness_mm"]))),
        "samples_v": max(8, min(48, int(base["samples_v"]))), "part_az_deg": float(base["part_az_deg"]) % 360.0, "seed": int(base["seed"]),
    })
    anchors = copy.deepcopy(DEFAULT_ANCHORS)
    raw_anchors = recipe.get("anchors") or {}
    if not isinstance(raw_anchors, dict):
        raise ValueError("anchors must be a dict")
    for name, cfg in raw_anchors.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"anchor {name!r} must be a dict")
        anchors[str(name)] = {
            "az": float(cfg.get("az", 180.0)) % 360.0, "el": max(-55.0, min(88.0, float(cfg.get("el", 30.0)))),
            "offset_hu": max(0.01, min(0.35, float(cfg.get("offset_hu", 0.06)))), "radius_hu": max(0.015, min(0.25, float(cfg.get("radius_hu", 0.065)))),
        }

    raw_steps = recipe.get("steps") or []
    if not isinstance(raw_steps, list):
        raise ValueError("steps must be a list")
    if len(raw_steps) > 32:
        raise ValueError("steps cannot exceed 32 entries")
    seen_ids = set()
    steps = []
    for idx, st in enumerate(raw_steps):
        if not isinstance(st, dict):
            raise ValueError(f"step[{idx}] must be a dict")
        kind = str(st.get("kind") or "").strip().lower()
        if kind not in SALON_STEP_KINDS:
            raise ValueError(f"step[{idx}] unsupported kind {kind!r} (allowed: {', '.join(SALON_STEP_KINDS)})")
        sid = str(st.get("step_id") or f"{kind}_{idx:02d}").strip()
        if sid in seen_ids:
            raise ValueError(f"Duplicate step_id {sid!r}")
        seen_ids.add(sid)
        clean = dict(st)
        clean["step_id"] = sid
        clean["kind"] = kind
        clean["enabled"] = bool(st.get("enabled", True))
        if "zone" in clean and clean["zone"] is not None:
            z = str(clean["zone"])
            if z not in SALON_ZONES and not z.startswith("group:"):
                raise ValueError(f"step {sid!r} unknown zone {z!r}")
        steps.append(clean)

    out = {"schema": "angelo-hair-salon/1", "preset": str(recipe.get("preset") or ""), "base_hair": base, "anchors": anchors, "steps": steps, "dye_ops": list(recipe.get("dye_ops") or [])}
    if isinstance(recipe.get("guide_cage"), dict):
        out["guide_cage"] = copy.deepcopy(recipe["guide_cage"])
    return out


def available_step_id(recipe, stem):
    """Keep existing step references stable when adding a repeated style or reusing a removed slot."""
    used = {step["step_id"] for step in validate_salon_recipe(recipe)["steps"]}
    candidate, index = stem, 2
    while candidate in used:
        candidate, index = f"{stem}_{index}", index + 1
    return candidate


def patch_salon_recipe(recipe, *, patch_action, step_id="", step=None, enabled=None):
    """Apply a non-destructive step edit or untie toggle on a validated salon recipe (NO_NUMPY_OK)."""
    rec = validate_salon_recipe(copy.deepcopy(recipe))
    act = str(patch_action or "").upper()
    steps = rec["steps"]

    if act == "UNTIE_ALL":
        for st in steps:
            if st["kind"] in ("tie", "braid", "topsy_tail", "bun", "coil", "ornament"):
                st["enabled"] = False
        return validate_salon_recipe(rec)

    if act == "ADD":
        if not isinstance(step, dict):
            raise ValueError("ADD requires a 'step' dict")
        new_st = dict(step)
        if step_id and "step_id" not in new_st:
            new_st["step_id"] = step_id
        if not new_st.get("step_id"):
            kind = str(new_st.get("kind") or "").strip().lower()
            new_st["step_id"] = available_step_id(rec, f"{kind}_{len(steps):02d}")
        steps.append(new_st)
        return validate_salon_recipe(rec)
    if not step_id:
        raise ValueError(f"{act} requires 'step_id'")
    matches = [i for i, s in enumerate(steps) if s["step_id"] == step_id]
    if not matches:
        raise KeyError(f"Unknown salon step_id {step_id!r}")
    idx = matches[0]
    if act == "REMOVE":
        steps.pop(idx)
    elif act == "UNTIE":
        steps[idx]["enabled"] = False
    elif act == "TOGGLE":
        steps[idx]["enabled"] = (not steps[idx]["enabled"]) if enabled is None else bool(enabled)
    elif act == "UPDATE":
        if not isinstance(step, dict):
            raise ValueError("UPDATE requires a 'step' dict")
        steps[idx] = {**steps[idx], **step, "step_id": step_id}
    else:
        raise ValueError(f"Unsupported patch_action {act!r}")
    return validate_salon_recipe(rec)


from .guide_cage_spec import find_existing_by_live_name as _find_existing_by_live_name, pending_rename_conflict as _pending_rename_conflict, resolve_logical_ref_name as _resolve_logical_ref_name, staged_live_name as _staged_live_name


def validate_hair_salon_staged(context, p, prior_created, resolve_ref, require_write_path_fn):
    """Fail-closed PREVIEW/staging validator for ``hair_salon_ops`` (zero writes, NO_NUMPY_OK)."""
    from pathlib import Path
    from . import salon_plan
    from .guide_cage_spec import HAIR_GUIDE_CAGE_PROP

    op, will_create, ext_effects = str(p.get("operation") or "").upper(), [], []
    head_ref, target_ref, root_ref = (str(p.get(k) or "").strip() for k in ("head_object", "target", "root_name"))

    aliases_map = getattr(context, "aliases", None) or {}
    def _alias_hit(ref):
        cands = (ref, ref.lstrip("$")) if ref.startswith("$") else (ref,)
        for k in cands:
            if k in aliases_map:
                return True, aliases_map[k]
        return False, None

    head_obj = None
    if head_ref:
        h_in_al, h_al_obj = _alias_hit(head_ref)
        if h_in_al:
            head_obj = h_al_obj
            if isinstance(head_obj, str) or getattr(head_obj, "type", "") != "MESH":
                raise ValueError(f"head_object '{head_ref}' (type={getattr(head_obj, 'type', type(head_obj).__name__)}) is not a MESH")
        elif head_ref not in prior_created:
            head_obj = resolve_ref(context, head_ref, "head_object", expected_type="MESH", require_editable=False)
    head_nm = _resolve_logical_ref_name(context, head_ref, head_obj) if head_ref else ""

    extras = context.extras if isinstance(getattr(context, "extras", None), dict) else {}
    planned_aliases = extras.get("v400_planned_aliases", {})
    planned_kinds = extras.get("v400_planned_alias_kinds", {})
    planned_auth = extras.get("v400_planned_alias_auth", {})
    roots = extras.setdefault("v400_planned_hair_roots", {})

    def _kind(name, fallback):
        return roots[name]["kind"] if name in roots else fallback

    def _is_cage(name, obj):
        if name in roots:
            return roots[name]["kind"] == "hair_guide_cage"
        return HAIR_GUIDE_CAGE_PROP in obj

    def _current(name, obj, ref):
        if name in roots:
            return roots[name]
        original = (getattr(context, "originals", None) or {}).get(ref)
        try:
            if original is not None:
                return salon_plan.existing_root(original, getattr(context, "live_scene", None))
            return salon_plan.existing_root(obj, context.scene)
        except (TypeError, AttributeError, OverflowError, KeyError) as exc:
            raise ValueError(f"Invalid Hair Salon metadata on '{name}': {exc}") from exc

    def _resolve_existing_hair_target(eff_ref, *, require_editable, require_cage):
        in_al, a_obj = _alias_hit(eff_ref)
        if eff_ref.startswith("$") and eff_ref.lstrip("$") in planned_aliases and not in_al:
            ak = eff_ref.lstrip("$")
            name = str(planned_aliases[ak])
            if _kind(name, planned_kinds.get(ak)) not in ("hair_guide_cage", "hair_salon", "hair_cards_only"):
                raise ValueError(f"target '{eff_ref}' is not a Hair Salon / Guide Cage root")
            obj = None
        elif not in_al and eff_ref in prior_created:
            name, obj = eff_ref, None
        else:
            obj = a_obj if in_al else resolve_ref(context, eff_ref, "target", require_editable=require_editable)
            if isinstance(obj, str):
                raise ValueError(f"target '{eff_ref}' is not a valid hair object")
            name = _staged_live_name(context, eff_ref, obj)
        current = _current(name, obj, eff_ref)
        if require_cage and current["kind"] != "hair_guide_cage":
            raise ValueError(f"target '{eff_ref}' is not a Guide Cage root")
        return name, current

    def _record(name, current, allow_replace):
        try:
            state = salon_plan.plan_root(p, current)
        except (TypeError, OverflowError, KeyError) as exc:
            raise ValueError(str(exc)) from exc
        roots[name] = state
        extras["_last_hair_salon_auth"] = {
            "allow_replace": allow_replace, "allowed_names": [name] if allow_replace else [],
            "resolved_name": name, "output_kind": state["kind"], "has_mesh": state["has_mesh"],
        }

    if op in ("GUIDE_CAGE_PATCH", "PATCH_STEP", "ZONE_DYE", "BLOW_DRY"):
        eff_t = target_ref or root_ref
        if not eff_t:
            raise ValueError(f"hair_salon_ops {op} requires 'target' (existing hair root)")
        name, current = _resolve_existing_hair_target(eff_t, require_editable=True, require_cage=(op == "GUIDE_CAGE_PATCH"))
        if op == "ZONE_DYE" and not current["has_mesh"]:
            raise ValueError(f"ZONE_DYE target '{eff_t}' has no materialized lock meshes (GUIDES_ONLY or HAIR_CARDS only)")
        _record(name, current, True)
    elif op == "GUIDE_CAGE_RENDER_4VIEW":
        eff_t = target_ref or root_ref
        if not eff_t:
            raise ValueError("hair_salon_ops GUIDE_CAGE_RENDER_4VIEW requires 'target'")
        _resolve_existing_hair_target(eff_t, require_editable=False, require_cage=True)
        out_p = str(p.get("output_path") or "").strip()
        if not out_p:
            raise ValueError("GUIDE_CAGE_RENDER_4VIEW requires 'output_path'")
        if Path(out_p).suffix.lower() != ".png":
            raise ValueError(f"GUIDE_CAGE_RENDER_4VIEW output_path must end with '.png', got {out_p!r}")
        ext_effects.append(f"write_file:{require_write_path_fn(out_p, forbid_symlinks=True)}")
    elif op == "GUIDE_CAGE_BUILD":
        reuses_existing, reused_name = False, ""
        if target_ref:
            t_in_al, a_obj = _alias_hit(target_ref)
            if t_in_al:
                if isinstance(a_obj, str):
                    raise ValueError(f"GUIDE_CAGE_BUILD target '{target_ref}' is not a head MESH or Guide Cage root")
                a_nm = _staged_live_name(context, target_ref, a_obj)
                if getattr(a_obj, "type", "") == "MESH":
                    head_nm = head_nm or a_nm
                elif getattr(a_obj, "type", "") == "EMPTY" and _is_cage(a_nm, a_obj):
                    if root_ref and root_ref != a_nm:
                        raise ValueError(f"Conflicting GUIDE_CAGE_BUILD target '{a_nm}' and root_name '{root_ref}'")
                    reuses_existing, reused_name = True, a_nm
                else:
                    raise ValueError(f"GUIDE_CAGE_BUILD target '{target_ref}' (type={getattr(a_obj, 'type', '?')}) is not a head MESH or Guide Cage root")
            elif target_ref.startswith("$") and target_ref.lstrip("$") in planned_aliases:
                ak = target_ref.lstrip("$")
                p_nm = str(planned_aliases[ak])
                if _kind(p_nm, planned_kinds.get(ak)) == "hair_guide_cage":
                    if root_ref and root_ref != p_nm:
                        raise ValueError(f"Conflicting GUIDE_CAGE_BUILD target '{p_nm}' and root_name '{root_ref}'")
                    reused_name, reuses_existing = p_nm, bool(planned_auth.get(ak))
                elif _kind(p_nm, planned_kinds.get(ak)) in ("hair_salon", "hair_cards_only"):
                    raise ValueError(f"GUIDE_CAGE_BUILD target '{target_ref}' is a non-cage Hair Salon root, not a head MESH or Guide Cage root")
                else:
                    head_nm = head_nm or p_nm
            elif target_ref in prior_created:
                if target_ref in roots:
                    if roots[target_ref]["kind"] != "hair_guide_cage":
                        raise ValueError(f"GUIDE_CAGE_BUILD target '{target_ref}' is not a Guide Cage")
                    if root_ref and root_ref != target_ref:
                        raise ValueError(f"Conflicting GUIDE_CAGE_BUILD target '{target_ref}' and root_name '{root_ref}'")
                    reused_name = target_ref
                else:
                    head_nm = head_nm or target_ref
            else:
                obj = resolve_ref(context, target_ref, "target", require_editable=False)
                if obj is not None:
                    obj_live_nm = _staged_live_name(context, target_ref, obj)
                    if obj.type == "EMPTY" and _is_cage(obj_live_nm, obj):
                        resolve_ref(context, target_ref, "target", require_editable=True)
                        if root_ref and root_ref != obj_live_nm:
                            raise ValueError(f"Conflicting GUIDE_CAGE_BUILD target '{obj_live_nm}' and root_name '{root_ref}'")
                        reuses_existing, reused_name = True, obj_live_nm
                    elif obj.type == "MESH":
                        head_nm = head_nm or obj_live_nm
                    else:
                        raise ValueError(f"GUIDE_CAGE_BUILD target '{target_ref}' (type={obj.type}) is not a head MESH or Guide Cage root")
        nm = root_ref or (reused_name if reused_name else (f"{head_nm}_HairGuideCage" if head_nm else "Angelo_HairGuideCage"))
        if nm in roots and roots[nm]["kind"] != "hair_guide_cage":
            raise ValueError(f"Refusing to overwrite non-guide-cage object '{nm}'")
        existing = _find_existing_by_live_name(context, nm)
        if existing is not None:
            ex_live_nm = _staged_live_name(context, None, existing)
            if existing.type != "EMPTY" or HAIR_GUIDE_CAGE_PROP not in existing:
                raise ValueError(f"Refusing to overwrite non-guide-cage object '{nm}' (type={existing.type})")
            if not reuses_existing or reused_name != ex_live_nm:
                raise ValueError(f"Guide Cage '{nm}' already exists; pass its handle as 'target' (in write_set) or choose a distinct 'root_name'.")
        elif not reuses_existing and nm not in prior_created:
            if _pending_rename_conflict(context, nm):
                raise ValueError(f"Hair root name '{nm}' conflicts with a pending rename in this program; commit the rename first or use a distinct 'root_name'.")
            will_create.append(nm)
        _record(nm, None, reuses_existing)
    elif op == "COMPILE":
        t_nm, t_auth, target = "", False, None
        if target_ref:
            t_in_al, a_obj = _alias_hit(target_ref)
            if t_in_al:
                if isinstance(a_obj, str) or getattr(a_obj, "type", "") != "EMPTY":
                    raise ValueError(f"Refusing to overwrite non-Empty target '{_staged_live_name(context, target_ref, a_obj)}'")
                t_nm, t_auth, target = _staged_live_name(context, target_ref, a_obj), True, a_obj
            elif target_ref.startswith("$") and target_ref.lstrip("$") in planned_aliases:
                ak = target_ref.lstrip("$")
                pk = planned_kinds.get(ak)
                if pk not in ("hair_guide_cage", "hair_salon", "hair_cards_only"):
                    raise ValueError(f"Refusing to overwrite non-hair planned target '{target_ref}'")
                p_nm = str(planned_aliases[ak])
                t_nm, t_auth = p_nm, bool(planned_auth.get(ak))
            elif target_ref not in prior_created:
                t_obj = resolve_ref(context, target_ref, "target", require_editable=True)
                if t_obj is not None:
                    t_live_nm = _staged_live_name(context, target_ref, t_obj)
                    if t_obj.type != "EMPTY":
                        raise ValueError(f"Refusing to overwrite non-Empty target '{t_live_nm}' (type={t_obj.type})")
                    t_nm, t_auth, target = t_live_nm, True, t_obj
            else:
                t_nm = target_ref
        if root_ref and t_nm and root_ref != t_nm:
            raise ValueError(f"Conflicting COMPILE target '{t_nm}' and root_name '{root_ref}'")
        nm = root_ref or t_nm or "Angelo_HairSalon"
        existing = _find_existing_by_live_name(context, nm)
        if existing is not None:
            ex_live_nm = _staged_live_name(context, None, existing)
            if existing.type != "EMPTY":
                raise ValueError(f"Refusing to overwrite non-Empty object '{nm}' (type={existing.type})")
            if not t_auth or t_nm != ex_live_nm:
                raise ValueError(f"Hair root '{nm}' already exists; pass its handle as 'target' (in write_set) or choose a distinct 'root_name'.")
        elif not t_auth and nm not in prior_created:
            if _pending_rename_conflict(context, nm):
                raise ValueError(f"Hair root name '{nm}' conflicts with a pending rename in this program; commit the rename first or use a distinct 'root_name'.")
            will_create.append(nm)
        current = _current(nm, target, target_ref) if nm in roots or target is not None else None
        _record(nm, current, t_auth)
    return will_create, ext_effects
