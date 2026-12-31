# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-source, byte-stable Two-Tier Action Signature Card (NO_NUMPY_OK).

Replaces the flat 183-name deferred comma wall across Codex, Claude Direct,
Gemini API, Antigravity ACP, and External MCP with:
* Tier 0 routing card (``tier0_surface.compact_routing_card``);
* Tier A: exact compact TypeScript signatures for ~38 high-frequency core
  actions plus critical one-line behavioral notes;
* Tier B: every remaining registered action kind grouped into 12 clear domains
  with a deterministic 1-line typed signature generated directly from
  ``action_catalog.OPERATION_SCHEMAS``.
"""

import functools

from . import tier0_surface
from .action_signature_card_data import (
    DISCRIMINATOR_PARAMS,
    DOMAIN_ORDER,
    LEGACY_SUPERSEDED_VERBS,
    TASK_VERB_CHOOSER,
    TIER_A_CORE_ACTIONS,
    _CONDITIONAL_NOTES,
    _DOMAIN_RULES,
    _PRIORITY_ENUMS,
    _PRIORITY_PARAMS,
)


def classify_domain(kind):
    """Deterministically assign any action kind to one of the 12 domain groups."""
    for domain, prefixes in _DOMAIN_RULES:
        for pref in prefixes:
            if kind.startswith(pref) or pref in kind:
                return domain
    return "Scene, Pipeline & Utility"


def _short_type(prop_schema, defs=None, *, max_enums=3, full_enum=False, allow_discriminator=True):
    """Render a compact 1-token type label from a JSON Schema property."""
    if not isinstance(prop_schema, dict):
        return "any"
    if "$ref" in prop_schema and defs:
        ref = prop_schema["$ref"]
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            prop_schema = defs.get(ref[len("#/$defs/"):], prop_schema)
    if "const" in prop_schema:
        return repr(prop_schema["const"])
    if "enum" in prop_schema and isinstance(prop_schema["enum"], list):
        if full_enum or (allow_discriminator and prop_schema.get("_discriminator_enum")):
            return "|".join(str(v) for v in prop_schema["enum"])
        vals = [str(v) for v in prop_schema["enum"][:max_enums]]
        joined = "|".join(vals)
        if len(joined) > 32:
            vals = vals[:2]
            joined = "|".join(vals)
        suffix = "|…" if len(prop_schema["enum"]) > len(vals) else ""
        return joined + suffix
    union = prop_schema.get("oneOf") or prop_schema.get("anyOf")
    if isinstance(union, list) and union:
        non_null = [v for v in union if isinstance(v, dict) and v.get("type") != "null"]
        if len(non_null) == 1:
            return _short_type(non_null[0], defs, max_enums=max_enums, full_enum=full_enum, allow_discriminator=allow_discriminator) + "?"
        parts = [_short_type(v, defs, max_enums=2, full_enum=full_enum, allow_discriminator=allow_discriminator) for v in non_null[:2]]
        return "|".join(dict.fromkeys(parts))
    t = prop_schema.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        base = non_null[0] if non_null else "any"
        return _abbrev_type(base) + ("?" if "null" in t else "")
    if t == "array":
        items = prop_schema.get("items")
        if isinstance(items, dict):
            if prop_schema.get("minItems") == 3 and prop_schema.get("maxItems") == 3 and items.get("type") == "number":
                return "vec3"
            if prop_schema.get("minItems") == 4 and prop_schema.get("maxItems") == 4 and items.get("type") == "number":
                return "rgba"
            return _short_type(items, defs, max_enums=2, full_enum=full_enum, allow_discriminator=allow_discriminator) + "[]"
        return "arr"
    return _abbrev_type(t or "obj")


def _abbrev_type(t):
    return {"string": "str", "integer": "int", "number": "num", "boolean": "bool", "object": "obj"}.get(t, str(t))


def _param_object(op_schema):
    """Extract (properties, required_set, defs) for an action's parameters."""
    if not isinstance(op_schema, dict):
        return {}, set(), {}
    defs = op_schema.get("$defs") or {}
    props = op_schema.get("properties") or {}
    params = props.get("parameters") if isinstance(props.get("parameters"), dict) else op_schema
    if isinstance(params, dict) and ("oneOf" in params or "anyOf" in params):
        variants = params.get("oneOf") or params.get("anyOf") or ()
        merged_props, common_req, literal_vals = {}, None, {}
        for v in variants:
            if not isinstance(v, dict):
                continue
            vp = v.get("properties") or {}
            for k, pv in vp.items():
                merged_props.setdefault(k, pv)
                if isinstance(pv, dict):
                    if "const" in pv:
                        literal_vals.setdefault(k, []).append(pv["const"])
                    elif isinstance(pv.get("enum"), list):
                        literal_vals.setdefault(k, []).extend(pv["enum"])
            vr = set(v.get("required") or ())
            common_req = vr if common_req is None else (common_req & vr)
        common_req = common_req or set()
        for k, vals in literal_vals.items():
            uniq = list(dict.fromkeys(vals))
            if len(uniq) > 1:
                entry = {"type": "string", "enum": uniq}
                if k in common_req or k in DISCRIMINATOR_PARAMS:
                    entry["_discriminator_enum"] = True
                merged_props[k] = entry
        return merged_props, common_req, defs
    p_props = params.get("properties") if isinstance(params, dict) else {}
    p_req = set(params.get("required") or ()) if isinstance(params, dict) else set()
    return (p_props if isinstance(p_props, dict) else {}), p_req, defs


def format_action_signature(kind, op_schema, *, target_tag="obj", max_params=5, max_enums=3, sep=", ", full_discriminators=True):
    """Render one deterministic, compact signature line for ``kind``."""
    p_props, p_req, defs = _param_object(op_schema)
    prio = _PRIORITY_PARAMS.get(kind, ())
    prio_rank = {k: i for i, k in enumerate(prio)}
    ordered = sorted(
        p_props.keys(),
        key=lambda k: (k not in p_req, prio_rank.get(k, len(prio)), k not in DISCRIMINATOR_PARAMS, k),
    )
    parts = []
    for key in ordered[:max_params]:
        ps = p_props[key]
        pref = _PRIORITY_ENUMS.get((kind, key))
        if pref and isinstance(ps, dict) and isinstance(ps.get("enum"), list):
            vals = ps["enum"]
            ordered_vals = [v for v in pref if v in vals] + [v for v in vals if v not in pref]
            ps = dict(ps, enum=ordered_vals)
        is_disc = (key in p_req or key in DISCRIMINATOR_PARAMS)
        t_str = _short_type(ps, defs, max_enums=max_enums, full_enum=(full_discriminators and is_disc),
                            allow_discriminator=full_discriminators)
        opt = "" if key in p_req else "?"
        parts.append("%s%s:%s" % (key, opt, t_str))
    if len(ordered) > max_params:
        parts.append("+%d" % (len(ordered) - max_params))
    sig = "%s[%s](%s)" % (kind, target_tag, sep.join(parts))
    note = _CONDITIONAL_NOTES.get(kind)
    return "%s // %s" % (sig, note) if note else sig


def compact_enum_summary(kind, key_name, prop_schema, max_bytes=165):
    """Project wide discriminator enums cleanly so Tier-2 compact signatures never collapse params to {}."""
    vals = prop_schema.get("enum") if isinstance(prop_schema, dict) else None
    if not isinstance(vals, list) or len(vals) <= 8:
        return None
    pref = _PRIORITY_ENUMS.get((kind, key_name))
    if pref:
        picked = [v for v in pref if v in vals]
        while picked:
            omitted = len(vals) - len(picked)
            out = "|".join(picked) + (f"|…(+{omitted})" if omitted > 0 else "")
            if len(out.encode("utf-8")) <= max_bytes or len(picked) <= 2:
                return out
            picked.pop()
    head = [str(v) for v in vals[:2]]
    tail = [str(v) for v in vals[-4:]]
    omitted = len(vals) - len(head) - len(tail)
    out = "|".join(head) + f"|…(+{omitted})|" + "|".join(tail)
    while len(out.encode("utf-8")) > max_bytes and len(tail) > 1:
        tail = tail[1:]
        omitted = len(vals) - len(head) - len(tail)
        out = "|".join(head) + f"|…(+{omitted})|" + "|".join(tail)
    return out


def _target_sets():
    from . import action_schemas as _as
    from .scene_binding import SCENE_KINDS, SCENE_OR_OBJECT_KINDS
    return frozenset(getattr(_as, "CREATE_KINDS", ())), SCENE_KINDS, SCENE_OR_OBJECT_KINDS


def _target_tag_for(kind, create_kinds, scene_kinds, dual_kinds=()):
    if kind in create_kinds:
        return "create"
    if kind in scene_kinds:
        return "scene"
    if kind in dual_kinds:
        return "scene|obj"
    return "obj"


def signature_for_kind(kind):
    """Return a single signature line for ``kind`` (used in self-healing errors)."""
    from . import action_schemas as _as
    schema = _as.OPERATION_SCHEMAS.get(kind) or _as.ACTION_SCHEMAS.get(kind)
    if schema is None:
        return None
    create_kinds, scene_kinds, dual_kinds = _target_sets()
    tag = _target_tag_for(kind, create_kinds, scene_kinds, dual_kinds)
    return format_action_signature(kind, schema, target_tag=tag, max_params=12, max_enums=5)


@functools.lru_cache(maxsize=8)
def _render_cached(kinds_key, include_mcp, max_tier_b_params):
    from . import action_schemas as _as
    op_schemas = _as.OPERATION_SCHEMAS
    create_kinds, scene_kinds, dual_kinds = _target_sets()

    lines = [
        tier0_surface.compact_routing_card(include_mcp=include_mcp),
        "",
        *TASK_VERB_CHOOSER,
        "",
        "Action signature card — each line maps to {kind, target: o<n>|$alias|null, parameters: {...}}.",
        "Tags: [create]=target:null (use alias), [scene]=scene handle or null, [scene|obj]=scene or obj, [obj]=o<n> or $alias.",
        "Common structs: FaceSelector={normal?,normal_angle?,area_min?,area_max?,preset?}; SubdivisionSettings={levels?,render_levels?}; MirrorSettings={axes?,use_merge_vertices?}.",
        "Call angelo_action_catalog_search (scope=ACTION|TOOL|NODE_TYPE|FEATURE, family_index=true) for nested schemas, studios, or examples.",
        "",
        "## Core Actions (Tier A — highest frequency)",
    ]
    tier_a_present = [k for k in TIER_A_CORE_ACTIONS if k in op_schemas and k not in LEGACY_SUPERSEDED_VERBS]
    tier_a_set = set(tier_a_present)
    for k in tier_a_present:
        lines.append(format_action_signature(
            k, op_schemas[k], target_tag=_target_tag_for(k, create_kinds, scene_kinds, dual_kinds),
            max_params=7, max_enums=4,
        ))

    grouped = {d: [] for d in DOMAIN_ORDER}
    for k in sorted(op_schemas):
        if k in tier_a_set or k in LEGACY_SUPERSEDED_VERBS:
            continue
        grouped[classify_domain(k)].append(k)

    for domain in DOMAIN_ORDER:
        items = grouped[domain]
        if not items:
            continue
        lines.append("")
        lines.append("## %s (%d)" % (domain, len(items)))
        for k in items:
            lines.append(format_action_signature(
                k, op_schemas[k], target_tag=_target_tag_for(k, create_kinds, scene_kinds, dual_kinds),
                max_params=min(max_tier_b_params, 2), max_enums=3, sep=",", full_discriminators=False,
            ))
    legacy_items = [
        "%s[%s](->%s)" % (k, _target_tag_for(k, create_kinds, scene_kinds, dual_kinds), LEGACY_SUPERSEDED_VERBS[k])
        for k in LEGACY_SUPERSEDED_VERBS if k in op_schemas
    ]
    if legacy_items:
        lines.append("")
        lines.append("Legacy aliases (supported; prefer canonical verbs): " + ", ".join(legacy_items))
    return "\n".join(lines)


def render_signature_card(*, include_mcp=False, max_tier_b_params=3):
    """Return the complete, byte-stable, deterministic Two-Tier Action Signature Card."""
    from . import action_schemas as _as
    kinds_key = tuple(sorted(_as.OPERATION_SCHEMAS.keys()))
    return _render_cached(kinds_key, bool(include_mcp), int(max_tier_b_params))


def render_compact_codex_card(already_exact=()):
    """Compact grouped card for Codex instructions: v3.3.0 core signatures + grouped deferred names."""
    from . import action_schemas as _as
    op_schemas = _as.OPERATION_SCHEMAS
    create_kinds, scene_kinds, dual_kinds = _target_sets()
    exact = frozenset(already_exact)
    v330_highlights = [
        k for k in TIER_A_CORE_ACTIONS
        if k in op_schemas and k not in exact and k not in LEGACY_SUPERSEDED_VERBS
    ]
    lines = ["v3.3.0 procedural & domain kinds (exact via angelo_action_catalog_search or angelo_agent_capabilities):"]
    for k in v330_highlights:
        lines.append(format_action_signature(
            k, op_schemas[k], target_tag=_target_tag_for(k, create_kinds, scene_kinds, dual_kinds),
            max_params=6, max_enums=3,
        ))
    shown = exact | set(v330_highlights) | set(LEGACY_SUPERSEDED_VERBS)
    grouped = {d: [] for d in DOMAIN_ORDER}
    for k in sorted(op_schemas):
        if k not in shown:
            grouped[classify_domain(k)].append(k)
    lines.append("Other action kinds by domain ({family:\"ACTIONS\"} or angelo_action_catalog_search):")
    for domain in DOMAIN_ORDER:
        items = grouped[domain]
        if items:
            lines.append("%s: %s" % (domain, ",".join(items)))
    return "\n".join(lines)


def clear_cache():
    _render_cached.cache_clear()
