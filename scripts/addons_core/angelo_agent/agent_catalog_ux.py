# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Coding-Agent UX Layer: On-Demand Schema Catalog Search, Routing Hints,
Read-Only Program Classification & Self-Healing Typed Validation Errors (NO_NUMPY_OK)."""

import difflib
import re

from .agent_catalog_data import (  # noqa: F401 - re-exported public & internal data.
    ACTION_ALIASES,
    ACTION_ROUTING_HINTS,
    SAMPLE_OBJECT_HANDLE,
    SAMPLE_REF_HANDLE,
    SAMPLE_REF_HANDLE_2,
    SAMPLE_SCENE_HANDLE,
    _CORE_SUMMARIES,
    _KIND_TO_ALIASES,
)
from .agent_catalog_examples import (  # noqa: F401 - re-exported public & internal helpers.
    READ_ONLY_ALWAYS_KINDS,
    READ_ONLY_OP_VALUES,
    _MINIMAL_PARAM_OVERRIDES,
    _ReadOnlySceneContext,
    _compact_param_summary,
    _pick_number,
    _primary_object_schema,
    _synthesize_string,
    _synthesize_value,
    _unwrap_schema,
    execute_read_only_program,
    is_pure_catalog_program,
    is_read_only_operation,
    is_read_only_program,
    is_read_only_tool_call,
    minimal_example_for_action,
    run_pure_catalog_program,
)

_OP_INDEX_RE = re.compile(r"operations\[(\d+)\]")
_CATALOG_CACHE = {"key": None, "data": None, "index": None, "create_kinds": frozenset()}


def _base_schema_cache_key():
    try:
        from . import action_schemas as base_s
        base_map = getattr(base_s, "ACTION_SCHEMAS", getattr(base_s, "SCHEMAS", {}))
        return (len(base_map), tuple(base_map.keys()))
    except Exception:
        return None


def _create_kinds():
    key = _base_schema_cache_key()
    if key is not None and _CATALOG_CACHE["key"] == key and _CATALOG_CACHE["data"] is not None:
        return _CATALOG_CACHE["create_kinds"]
    try:
        from . import action_schemas as base_s
        return frozenset(getattr(base_s, "CREATE_KINDS", ()))
    except Exception:
        return frozenset()


def _synthesize_summary(kind, schema, is_scene, is_create):
    """Deterministic fallback summary when an action has no explicit note."""
    human = kind.replace("_", " ").strip()
    scope_word = "Create" if is_create else ("Scene action:" if is_scene else "Object action:")
    obj_sc = _primary_object_schema(schema)
    props = obj_sc.get("properties") if isinstance(obj_sc, dict) else {}
    req = list(obj_sc.get("required") or ()) if isinstance(obj_sc, dict) else []
    op_vals = []
    if isinstance(props, dict):
        for key in ("operation", "mode", "type", "primitive", "action"):
            if key in props:
                u = _unwrap_schema(props[key])
                if "enum" in u:
                    op_vals = [str(v) for v in u["enum"][:6]]
                    break
                if "const" in u:
                    op_vals = [str(u["const"])]
                    break
    parts = [f"{scope_word} {human}."]
    if op_vals:
        parts.append("Modes: " + ", ".join(op_vals) + ".")
    if req:
        parts.append("Required: " + ", ".join(req[:6]) + ".")
    return " ".join(parts)


def _collect_all_actions():
    """Gather (schemas, notes, scene_kinds) across all Angelo action registries with 100% non-empty summaries.

    Cached by ``(len(ACTION_SCHEMAS), tuple(ACTION_SCHEMAS.keys()))`` so repeated queries avoid rebuilding.
    """
    cache_key = _base_schema_cache_key()
    if cache_key is not None and _CATALOG_CACHE["key"] == cache_key and _CATALOG_CACHE["data"] is not None:
        return _CATALOG_CACHE["data"]
    from . import action_v260_registry as r26, action_v300_registry as r30
    schemas = {}
    notes = {}
    scene_kinds = set()
    create_kinds = set()
    try:
        from . import action_schemas as base_s, scene_binding as sb, action_v250_registry as r25, kind_notes as kn
        schemas.update(getattr(base_s, "ACTION_SCHEMAS", getattr(base_s, "SCHEMAS", {})))
        scene_kinds.update(getattr(sb, "SCENE_KINDS", ()))
        create_kinds.update(getattr(base_s, "CREATE_KINDS", ()))
        notes.update(getattr(r25, "V250_NOTES", {}))
        for k in list(schemas.keys()):
            if k not in notes:
                kn_text = kn.note(k)
                if kn_text:
                    notes[k] = str(kn_text)
    except Exception:
        pass
    for reg, sk, nk, sck in (
        (r26, "V260_SCHEMAS", "V260_NOTES", "V260_SCENE_KINDS"),
        (r30, "V300_SCHEMAS", "V300_NOTES", "V300_SCENE_KINDS"),
    ):
        schemas.update(getattr(reg, sk, {}))
        notes.update(getattr(reg, nk, {}))
        scene_kinds.update(getattr(reg, sck, ()))
    for mod_name, sk, nk, sck in (
        ("game_dev_spec", "GAME_DEV_SCHEMAS", "GAME_DEV_NOTES", "GAME_DEV_SCENE_KINDS"),
        ("arch_bim_spec", "ARCH_BIM_SCHEMAS", "ARCH_BIM_NOTES", "ARCH_BIM_SCENE_KINDS"),
        ("pro_dcc_spec", "PRO_DCC_SCHEMAS", "PRO_DCC_NOTES", "PRO_DCC_SCENE_KINDS"),
        ("agent_ux_spec", "AGENT_UX_SCHEMAS", "AGENT_UX_NOTES", "AGENT_UX_SCENE_KINDS"),
    ):
        try:
            mod = __import__(f"{__package__}.{mod_name}", fromlist=[sk])
            schemas.update(getattr(mod, sk, {}))
            notes.update(getattr(mod, nk, {}))
            scene_kinds.update(getattr(mod, sck, ()))
        except Exception:
            pass
    for kind, schema in schemas.items():
        if kind in _CORE_SUMMARIES:
            existing = str(notes.get(kind, "")).strip()
            if not existing or existing.startswith("Omitted settings/inputs stay unchanged"):
                notes[kind] = _CORE_SUMMARIES[kind]
                continue
        if not str(notes.get(kind, "")).strip():
            desc = str(schema.get("description", "")).strip() if isinstance(schema, dict) else ""
            if desc and not desc.startswith("Omitted settings/inputs stay unchanged"):
                notes[kind] = desc
            else:
                notes[kind] = _synthesize_summary(kind, schema, kind in scene_kinds, kind in create_kinds)
    frozen_scene = frozenset(scene_kinds)
    frozen_create = frozenset(create_kinds)
    result = (schemas, notes, frozen_scene)
    if cache_key is not None:
        _CATALOG_CACHE["key"] = cache_key
        _CATALOG_CACHE["data"] = result
        _CATALOG_CACHE["index"] = None
        _CATALOG_CACHE["create_kinds"] = frozen_create
    return result


def _routing_hints_for(kind, valid_kinds):
    raw = ACTION_ROUTING_HINTS.get(kind) or {}
    see_also = [k for k in raw.get("see_also", ()) if k in valid_kinds and k != kind]
    instead_of = [k for k in raw.get("instead_of", ()) if k in valid_kinds and k != kind]
    out = {}
    if see_also:
        out["see_also"] = see_also
    if instead_of:
        out["instead_of"] = instead_of
    return out


def _search_index():
    """Return cached per-action search metadata keyed alongside ``_collect_all_actions()``."""
    schemas, notes, scene_kinds = _collect_all_actions()
    cached = _CATALOG_CACHE.get("index")
    if cached is not None:
        return schemas, notes, scene_kinds, cached
    index = []
    for kind, schema in schemas.items():
        kind_low = kind.lower()
        kind_parts = tuple(kind_low.split("_"))
        note = str(notes.get(kind, ""))
        note_low = note.lower()
        obj_sc = _primary_object_schema(schema)
        prop_map = (obj_sc.get("properties") or {}) if isinstance(obj_sc, dict) else {}
        props_low = tuple(p.lower() for p in prop_map.keys())
        enums_low = []
        op_enum = ()
        for pname, sp in prop_map.items():
            u = _unwrap_schema(sp)
            if "enum" in u:
                vals = [str(e) for e in u["enum"]]
                enums_low.extend(v.lower() for v in vals)
                if not op_enum and pname in ("operation", "mode", "action"):
                    op_enum = tuple(vals)
        req_fields = tuple(obj_sc.get("required") or ()) if isinstance(obj_sc, dict) else ()
        hints = _routing_hints_for(kind, schemas)
        alias_entries = tuple(_KIND_TO_ALIASES.get(kind, ()))
        alias_words = tuple(a for a, _r in alias_entries)
        alias_parts = tuple((a, tuple(a.split("_")), r) for a, r in alias_entries)
        hay = " ".join([
            kind_low, note_low, " ".join(props_low), " ".join(enums_low),
            " ".join(alias_words), " ".join(hints.get("see_also", ())), " ".join(hints.get("instead_of", ())),
        ])
        index.append((
            kind, schema, note, note_low, kind_low, kind_parts, props_low, tuple(enums_low),
            alias_parts, alias_words, hints, hay, req_fields, op_enum, len(prop_map),
        ))
    if _CATALOG_CACHE["data"] is not None:
        _CATALOG_CACHE["index"] = index
    return schemas, notes, scene_kinds, index


def _exact_parameters_schema(kind, fallback_schema=None):
    """Return the exact nested JSON schema for ``kind``'s parameters."""
    try:
        from . import plan_schema
        actions = plan_schema.lookup("ACTIONS", [kind]).get("actions") or ()
        if actions and isinstance(actions[0].get("parameters"), dict):
            return actions[0]["parameters"]
    except Exception:  # noqa: BLE001
        pass
    import copy
    return copy.deepcopy(fallback_schema) if isinstance(fallback_schema, dict) else None


def action_family_index():
    """Return an ultra-compact (< 2 KB) domain-by-domain index of all action families and canonical verbs."""
    from . import v330_tools_registry
    return v330_tools_registry.build_action_family_index()


def search_action_catalog(query="", category=None, limit=6, *, compact=None, include_schema=False, scope="ACTION", family_index=False, tool_context=None):
    """Search Angelo's catalog across ACTION (default), TOOL, NODE_TYPE, or FEATURE scopes, or return ``family_index``."""
    if family_index:
        return action_family_index()
    sc = str(scope or "ACTION").strip().upper()
    if sc == "TOOL":
        from . import v330_tools_registry
        return v330_tools_registry.search_tool_catalog(query=query, category=category, limit=limit, compact=compact, include_schema=include_schema, tool_context=tool_context)
    if sc == "NODE_TYPE":
        from . import v330_tools_registry
        return v330_tools_registry.search_node_type_catalog(query=query, family=category or "ALL", limit=limit)
    if sc == "FEATURE":
        from . import agent_discovery_guides
        return agent_discovery_guides.search_feature_catalog(query=query, category=category or "", limit=limit, include_schema=include_schema)
    schemas, _notes, scene_kinds, index = _search_index()
    create_kinds = _create_kinds()
    q_raw = str(query or "").strip().lower()
    tokens = [t for t in re.split(r"(?:[^\w]|_)+", q_raw) if t]
    tok_set = set(tokens)
    q_slug = "_".join(tokens)
    cat_tok = str(category or "").strip().lower()
    scored = []
    for (
        kind, schema, note, note_low, kind_low, kind_parts, props_low, enums_low,
        alias_parts, alias_words, hints, hay, req_fields, op_enum, prop_count,
    ) in index:
        if cat_tok and cat_tok not in hay:
            continue
        if not tokens:
            score = 1.0
        else:
            score = 0.0
            if q_raw == kind_low or (q_slug and q_slug == kind_low):
                score += 10000.0
            exact_alias_hit = False
            for alias_key, ap_parts, rank in alias_parts:
                if q_raw == alias_key or (q_slug and q_slug == alias_key):
                    score += max(1200.0, 2000.0 - rank * 40.0)
                    exact_alias_hit = True
                    break
            if not exact_alias_hit and len(tokens) >= 2:
                best_partial = 0.0
                for ak, ap_parts, rank in alias_parts:
                    if len(ap_parts) >= 2 and all(ap in tok_set for ap in ap_parts):
                        cand = max(400.0, 600.0 - rank * 20.0) + (120.0 if (q_slug and ak in q_slug) else 0.0) + min(80.0, (len(ap_parts) - 2) * 40.0)
                        if cand > best_partial:
                            best_partial = cand
                if best_partial > 0.0:
                    score += best_partial
            if not exact_alias_hit and q_raw and not q_raw.isascii():
                cjk_hits = [max(400.0, 650.0 - rank * 25.0) + min(220.0, len(ak) * 40.0) for ak, _ap, rank in alias_parts if len(ak) >= 2 and not ak.isascii() and ak in q_raw]
                if cjk_hits:
                    score += max(cjk_hits) + min(400.0, 120.0 * (len(cjk_hits) - 1))
            if q_slug and kind_low.startswith(q_slug) and kind_low != q_slug:
                score += max(200.0, 500.0 - len(kind_low) * 2.0)
            matched_kind_parts = 0
            for tok in tokens:
                if tok in kind_parts:
                    score += 25.0
                    matched_kind_parts += 1
                elif any(part.startswith(tok) for part in kind_parts):
                    score += 12.0
                elif tok in kind_low:
                    score += 6.0
                if any(tok == a or tok in a.split("_") for a in alias_words):
                    score += 8.0
                if tok in note_low:
                    score += 3.0
                if any(tok in p for p in props_low):
                    score += 2.0
                if any(tok in e for e in enums_low):
                    score += 1.5
            if matched_kind_parts == len(tokens):
                score += 40.0 - max(0, len(kind_parts) - len(tokens)) * 3.0
        if score > 0.0:
            scored.append((score, kind, schema, note, hints, kind_low, req_fields, op_enum, prop_count))
    scored.sort(key=lambda x: (-x[0], x[1]))
    lim = max(1, min(25, int(limit)))
    use_compact = (compact is True) or (compact is None and not include_schema and lim > 1)
    matches = []
    any_compact = False
    for _sc, kind, schema, note, hints, kind_low, req_fields, op_enum, prop_count in scored[:lim]:
        is_create, is_scene = kind in create_kinds, kind in scene_kinds
        scope = "create" if is_create else ("scene" if is_scene else "object")
        is_exact = (q_raw == kind_low) or (bool(q_slug) and q_slug == kind_low)
        want_full = bool(include_schema) or (compact is False) or (not use_compact) or (is_exact and compact is not True)
        if want_full:
            params_out, _raw_ex = _compact_param_summary(schema)
            entry = {
                "kind": kind,
                "target_scope": scope,
                "summary": note[:240],
                "parameters": params_out,
                "minimal_example": minimal_example_for_action(
                    kind, schema, scene_kinds=scene_kinds, create_kinds=create_kinds, query=q_raw,
                ),
            }
            if include_schema:
                exact_schema = _exact_parameters_schema(kind, schema)
                if exact_schema is not None:
                    entry["parameters_schema"] = exact_schema
        else:
            any_compact = True
            entry = {
                "kind": kind,
                "target_scope": scope,
                "summary": note[:160],
                "param_count": prop_count,
            }
            if req_fields:
                entry["required"] = list(req_fields)
            if op_enum:
                if tokens and len(op_enum) > 10:
                    ranked_ops = sorted(
                        op_enum,
                        key=lambda v: (
                            -sum(1 for tok in tokens if tok in v.lower()),
                            op_enum.index(v),
                        ),
                    )
                    entry["operations"] = ranked_ops[:10]
                else:
                    entry["operations"] = list(op_enum[:10])
                if len(op_enum) > 10:
                    entry["operations_total"] = len(op_enum)
        if hints.get("see_also"):
            entry["see_also"] = hints["see_also"]
        if hints.get("instead_of"):
            entry["instead_of"] = hints["instead_of"]
        matches.append(entry)
    out = {"ok": True, "total_actions": len(schemas), "query": str(query or ""), "matches": matches}
    if any_compact:
        out["compact"] = True
        out["hint"] = "Call with exact kind (limit=1) or include_schema=True for full parameters & minimal_example."
    return out


def format_self_healing_error(kind, error_message, params=None):
    """Turn a raw schema/validation error into a machine-actionable self-healing diagnostic payload."""
    schemas, _notes, scene_kinds = _collect_all_actions()
    create_kinds = _create_kinds()
    msg, kind_str = str(error_message or ""), str(kind or "")
    out = {"ok": False, "error_code": "VALIDATION_ERROR", "kind": kind_str, "message": msg}
    if kind_str not in schemas:
        close_k = difflib.get_close_matches(kind_str, list(schemas.keys()), n=3, cutoff=0.4)
        cat_hits = search_action_catalog(kind_str.replace("_", " "), limit=3, compact=True).get("matches", []) if kind_str else []
        suggestions = list(dict.fromkeys(close_k + [m["kind"] for m in cat_hits]))[:4]
        out["error_code"] = "UNKNOWN_ACTION_KIND"
        if suggestions:
            out["did_you_mean"] = suggestions[0]
            out["suggestions"] = suggestions
            out["minimal_example"] = minimal_example_for_action(
                suggestions[0], schemas[suggestions[0]], scene_kinds=scene_kinds, create_kinds=create_kinds,
            )
            hints = _routing_hints_for(suggestions[0], schemas)
            if hints.get("see_also"):
                out["see_also"] = hints["see_also"]
        return out

    schema = schemas[kind_str]
    obj_sc = _primary_object_schema(schema)
    props, req = obj_sc.get("properties") or {}, list(obj_sc.get("required") or ())
    out["minimal_example"] = minimal_example_for_action(
        kind_str, schema, scene_kinds=scene_kinds, create_kinds=create_kinds,
    )
    hints = _routing_hints_for(kind_str, schemas)
    if hints.get("see_also"):
        out["see_also"] = hints["see_also"]
    if hints.get("instead_of"):
        out["instead_of"] = hints["instead_of"]

    all_props = dict(props)
    if isinstance(schema, dict) and "oneOf" in schema and isinstance(schema["oneOf"], list):
        for var in schema["oneOf"]:
            if isinstance(var, dict) and isinstance(var.get("properties"), dict):
                all_props.update(var["properties"])

    if isinstance(params, dict):
        missing = [r for r in req if r not in params or params.get(r) is None]
        if missing:
            out["missing_fields"] = missing
        for k, v in params.items():
            if k not in all_props:
                out.update({"error_code": "UNKNOWN_PARAMETER", "field": k, "received": k,
                            "allowed_fields": sorted(all_props.keys())})
                close_p = difflib.get_close_matches(k, list(all_props.keys()), n=3, cutoff=0.4)
                if close_p:
                    out["did_you_mean"] = close_p[0]
                return out
            sp = _unwrap_schema(all_props[k])
            if "enum" in sp and v is not None and v not in sp["enum"]:
                allowed = list(sp["enum"])
                out.update({"error_code": "INVALID_ENUM", "field": k, "received": v, "allowed": allowed})
                low_map = {str(a).lower(): a for a in allowed}
                close_low = difflib.get_close_matches(str(v).lower(), list(low_map.keys()), n=2, cutoff=0.4)
                if close_low:
                    out["did_you_mean"] = low_map[close_low[0]]
                return out
            if ("minimum" in sp or "maximum" in sp) and isinstance(v, (int, float)) and not isinstance(v, bool):
                lo, hi = sp.get("minimum"), sp.get("maximum")
                if (lo is not None and v < lo) or (hi is not None and v > hi):
                    out.update({"error_code": "OUT_OF_RANGE", "field": k, "received": v, "range": [lo, hi]})
                    return out
        if missing:
            out.update({"error_code": "MISSING_REQUIRED_FIELD", "field": missing[0]})
    return out


def build_recovery_hint(tool_name, arguments, error_message, failed_operation=None):
    """Build a compact self-healing ``recovery_hint`` for desktop or MCP validation errors."""
    msg = str(error_message or "")
    args = arguments if isinstance(arguments, dict) else {}
    if tool_name == "angelo_scene_program":
        ops = args.get("operations")
        if isinstance(ops, list) and ops:
            idx = None
            if isinstance(failed_operation, dict) and isinstance(failed_operation.get("index"), int) and 0 <= failed_operation["index"] < len(ops):
                idx = failed_operation["index"]
            m = _OP_INDEX_RE.search(msg) if idx is None else None
            if m and 0 <= int(m.group(1)) < len(ops):
                idx = int(m.group(1))
            if idx is None:
                schemas, _notes, _sk = _collect_all_actions()
                idx = next((i for i, op in enumerate(ops) if isinstance(op, dict) and op.get("kind") not in schemas), 0)
            op = ops[idx] if isinstance(ops[idx], dict) else {}
            kind = (failed_operation.get("kind") if isinstance(failed_operation, dict) else None) or op.get("kind", "")
            hint = format_self_healing_error(kind, msg, op.get("parameters"))
            hint["operation_index"] = idx
            return hint
        return None
    try:
        from .tool_specs import TOOL_MAP
        spec = TOOL_MAP.get(tool_name)
    except Exception:
        spec = None
    if not isinstance(spec, dict):
        return None
    schema = spec.get("inputSchema") if isinstance(spec.get("inputSchema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    for k, v in args.items():
        if props and k not in props:
            out = {"ok": False, "error_code": "UNKNOWN_PARAMETER", "tool": tool_name, "message": msg,
                   "field": k, "received": k, "allowed_fields": sorted(props.keys())}
            close_p = difflib.get_close_matches(k, list(props.keys()), n=3, cutoff=0.4)
            if close_p:
                out["did_you_mean"] = close_p[0]
            return out
        if k in props:
            sp = _unwrap_schema(props[k])
            if "enum" in sp and v is not None and v not in sp["enum"]:
                allowed = list(sp["enum"])
                out = {"ok": False, "error_code": "INVALID_ENUM", "tool": tool_name, "message": msg,
                       "field": k, "received": v, "allowed": allowed}
                low_map = {str(a).lower(): a for a in allowed}
                close_low = difflib.get_close_matches(str(v).lower(), list(low_map.keys()), n=2, cutoff=0.4)
                if close_low:
                    out["did_you_mean"] = low_map[close_low[0]]
                return out
    return None


def attach_recovery_hint(payload, tool_name, arguments, error_message):
    """Best-effort attach ``recovery_hint`` to a rejection dict without ever masking the primary error."""
    try:
        hint = build_recovery_hint(tool_name, arguments, str(error_message or ""))
        if hint:
            payload["recovery_hint"] = hint
    except Exception:  # noqa: BLE001
        pass
    return payload
