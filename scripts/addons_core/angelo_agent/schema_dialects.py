# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-runtime JSON Schema dialect projections & lenient direct-call coercion (NO_NUMPY_OK).

Single source of truth for:
* Slim wire envelope for ``angelo_scene_program`` and ``angelo_scene_verify``;
* Gemini ``v1beta``-safe schema sanitization (no ``if/then/else/not``, explicit
  ``type`` alongside every ``enum``/``const``, non-empty object schemas, scalar
  unions projected to strings rather than objects);
* Compact thin typed stubs for deferred tools;
* Generalized unambiguous scalar/JSON coercion across all direct tools;
* Bounded parameter description preservation for External MCP.
"""

import contextlib, copy, json, math, re, threading  # noqa: E401

_JSON_TYPES = {
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool), "boolean": lambda v: isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool), "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict), "null": lambda v: v is None,
}
_SCALAR_TYPES = frozenset({"string", "integer", "number", "boolean"})
_NUM_SCALAR_TYPES = frozenset((int, float))
_FAST_NUMERIC_ARRAY_KEYS = frozenset({"verts", "faces", "faces_tris", "faces_quads", "edges", "uvs", "face_uvs", "heights", "points"})
_COERCED_TLS = threading.local()
_MAX_DESC_CHARS = 72


def _infer_json_type(value):
    if value is None: return "null"
    for name, pred in (("boolean", bool), ("integer", int), ("number", float), ("string", str), ("array", list), ("object", dict)):
        if isinstance(value, pred): return name
    return "string"


def _resolve_ref(node, defs, seen=None):
    seen, cur = (set() if seen is None else set(seen)), node
    while isinstance(cur, dict) and isinstance(cur.get("$ref"), str) and cur["$ref"].startswith("#/$defs/") and cur["$ref"] not in seen:
        seen.add(cur["$ref"])
        target = defs.get(cur["$ref"][8:])
        if not isinstance(target, dict): break
        cur = target
    return cur

def _flatten_union_variants(schema, defs=None, seen=None):
    if not isinstance(schema, dict): return []
    defs, seen = defs or {}, (set() if seen is None else seen)
    node = _resolve_ref(schema, defs, seen)
    if not isinstance(node, dict) or id(node) in seen: return []
    union, branch_seen = node.get("oneOf") or node.get("anyOf"), seen | {id(node)}
    if isinstance(union, list) and union:
        return [leaf for raw_v in union for leaf in _flatten_union_variants(raw_v, defs, branch_seen)]
    return [node]

def _variant_types(node):
    if not isinstance(node, dict): return set()
    t = node.get("type")
    if isinstance(t, str): return {t}
    if isinstance(t, list): return {x for x in t if isinstance(x, str)}
    if "const" in node: return {_infer_json_type(node["const"])}
    if isinstance(node.get("enum"), list) and node["enum"]: return {_infer_json_type(x) for x in node["enum"]}
    if "properties" in node or "additionalProperties" in node: return {"object"}
    return {"array"} if "items" in node else set()

def _schema_accepts_type(schema, type_name, defs=None):
    return any(type_name in _variant_types(v) for v in _flatten_union_variants(schema, defs))

def _variant_type(node):
    vts = _variant_types(node) - {"null"}
    if not vts: return None
    return next(iter(vts)) if len(vts) == 1 else ("number" if vts <= {"integer", "number"} else ("string" if "string" in vts else sorted(vts)[0]))


def _scalar_union_hint(variants):
    parts = []
    for v in variants:
        vt = _variant_type(v)
        if "const" in v: parts.append(repr(v["const"]))
        elif isinstance(v.get("enum"), list) and v["enum"]: parts.append("|".join(repr(x) for x in v["enum"][:6]))
        elif vt in ("integer", "number") and ("minimum" in v or "maximum" in v):
            lo, hi = v.get("minimum"), v.get("maximum")
            parts.append("%s(%s..%s)" % (vt, "" if lo is None else lo, "" if hi is None else hi))
        elif vt: parts.append(vt)
    return " | ".join(dict.fromkeys(parts))


def slim_program_envelope(tool_schema, *, max_operations=128, max_input_objects=256):
    """Return a compact (~1.2 KB) wire schema for ``angelo_scene_program``."""
    props = copy.deepcopy(tool_schema.get("properties") or {})
    binding_item = {"type": "object", "required": ["handle", "revision"], "additionalProperties": False,
                    "properties": {"handle": {"type": "string", "description": "Observed o<n> or scn: handle"},
                                   "revision": {"type": "string", "description": "Observed revision hex"}}}
    for key in ("read_set", "write_set"):
        if key in props:
            props[key] = {"type": "array", "maxItems": max_input_objects, "items": copy.deepcopy(binding_item),
                          "description": "Optional when handles were observed; inferred automatically."}
    props["operations"] = {
        "type": "array", "minItems": 1, "maxItems": max_operations,
        "description": "1-%d native actions from your signature card (kind, target?, parameters)." % max_operations,
        "items": {"type": "object", "required": ["kind"], "additionalProperties": True, "properties": {
            "kind": {"type": "string", "description": "Action kind from signature card"},
            "target": {"type": ["string", "null"], "description": "o<n> handle, $alias, or null for create/scene"},
            "parameters": {"type": "object", "additionalProperties": True, "description": "Action arguments"},
            "if_revision": {"type": "string", "description": "Optional explicit revision precondition"},
        }},
    }
    if "expected_checks" in props:
        props["expected_checks"] = {"type": "array", "maxItems": 32, "description": "Optional host assertions checked after staging.",
                                    "items": {"type": "object", "properties": {"kind": {"type": "string"}}, "required": ["kind"], "additionalProperties": True}}
    return {"type": "object", "properties": props, "required": list(tool_schema.get("required") or ("mode", "operations")), "additionalProperties": False}


def slim_verify_envelope(tool_schema):
    """Compact (~0.6 KB) wire envelope for ``angelo_scene_verify``."""
    props = copy.deepcopy(tool_schema.get("properties") or {})
    if "checks" in props:
        props["checks"] = {"type": "array", "minItems": 1, "maxItems": 32,
                           "items": {"type": "object", "properties": {"kind": {"type": "string"}}, "required": ["kind"], "additionalProperties": True}}
    return {"type": "object", "properties": props, "required": list(tool_schema.get("required") or ("checks",)), "additionalProperties": False}


def _append_desc_hint(base, hint):
    return (("%s (%s)" % (base, hint)) if base else hint)[:160]


def gemini_safe_schema(schema, *, _defs=None):
    """Convert any JSON Schema into a conservative Gemini ``v1beta``-safe schema."""
    if not isinstance(schema, dict): return schema
    defs = _defs if _defs is not None else (schema.get("$defs") or {})
    node, out = _resolve_ref(schema, defs), {}
    base_desc = node["description"].strip() if isinstance(node.get("description"), str) else ""
    if "const" in node:
        val = node["const"]
        out["type"] = _infer_json_type(val)
        if isinstance(val, str):
            out["enum"] = [val]
            if base_desc: out["description"] = base_desc[:160]
        else:
            out["description"] = _append_desc_hint(base_desc, "Allowed: %r" % (val,))
        return out
    # Flatten oneOf/anyOf unless root already declares concrete object properties (e.g., angelo_apply_recipe).
    union = node.get("oneOf") or node.get("anyOf")
    if isinstance(union, list) and union and not (isinstance(node.get("properties"), dict) and node["properties"]):
        resolved = _flatten_union_variants(node, defs)
        has_null = any("null" in _variant_types(v) for v in resolved)
        non_null = [v for v in resolved if _variant_types(v) != {"null"}]
        if len(non_null) == 1:
            base = gemini_safe_schema(non_null[0], _defs=defs)
            if has_null: base["nullable"] = True
            if base_desc and "description" not in base: base["description"] = base_desc[:160]
            return base
        types = {t for v in non_null for t in _variant_types(v)} - {"null"}
        if types == {"string"}: out["type"] = "string"
        elif types <= {"integer", "number"} and types: out["type"] = "integer" if types == {"integer"} else "number"
        elif types == {"array"}:
            out["type"] = "array"
            first_items = next((v.get("items") for v in non_null if isinstance(v.get("items"), dict)), None)
            out["items"] = gemini_safe_schema(first_items, _defs=defs) if first_items else {"type": "string"}
        elif "object" in types and not (types <= _SCALAR_TYPES):
            out["type"], out["additionalProperties"] = "object", True
        else:
            out["type"] = "string"
            hint = _scalar_union_hint(non_null)
            if hint: base_desc = _append_desc_hint(base_desc, "Allowed: " + hint if not base_desc else hint)
        if has_null: out["nullable"] = True
        if base_desc: out["description"] = base_desc[:160]
        return out
    raw_type = node.get("type")
    if isinstance(raw_type, list):
        non_null = [t for t in raw_type if t != "null"]
        out["type"] = ("number" if set(non_null) <= {"integer", "number"} and len(non_null) > 1
                       else ("string" if "string" in non_null and len(non_null) > 1 else (non_null[0] if non_null else "string")))
        if "null" in raw_type: out["nullable"] = True
    elif isinstance(raw_type, str): out["type"] = raw_type
    elif "properties" in node: out["type"] = "object"
    elif "items" in node: out["type"] = "array"
    elif isinstance(node.get("enum"), list) and node["enum"]: out["type"] = _infer_json_type(node["enum"][0])
    else: out["type"] = "object"
    if base_desc: out["description"] = base_desc[:160]
    if isinstance(node.get("enum"), list) and node["enum"]:
        enum_vals = [v for v in node["enum"] if v is not None]
        if len(enum_vals) < len(node["enum"]): out["nullable"] = True
        if enum_vals:
            etypes = {_infer_json_type(v) for v in enum_vals}
            out["type"] = next(iter(etypes)) if len(etypes) == 1 else ("number" if etypes <= {"integer", "number"} else "string")
            if all(isinstance(v, str) for v in enum_vals): out["enum"] = enum_vals
            else: out["description"] = _append_desc_hint(out.get("description", ""), "Allowed: " + " | ".join(repr(v) for v in enum_vals[:12]))
    for bound_key in ("minimum", "maximum", "minItems", "maxItems"):
        if bound_key in node and isinstance(node[bound_key], (int, float)): out[bound_key] = node[bound_key]
    if out["type"] == "object":
        raw_props = node.get("properties")
        if isinstance(raw_props, dict) and raw_props:
            out["properties"] = {k: gemini_safe_schema(v, _defs=defs) for k, v in raw_props.items()}
            req = [k for k in (node.get("required") or ()) if k in out["properties"]]
            if req: out["required"] = req
            if node.get("additionalProperties") is True: out["additionalProperties"] = True
        else: out["additionalProperties"] = True
    elif out["type"] == "array":
        items = node.get("items")
        out["items"] = gemini_safe_schema(items, _defs=defs) if isinstance(items, dict) else {"type": "string"}
    return out


def thin_typed_stub(tool, *, max_desc=_MAX_DESC_CHARS):
    """Build a compact typed stub preserving top-level properties, enums, and array item ``kind``."""
    src, stub_props = tool.get("inputSchema") or {}, {}
    for key, val in (src.get("properties") or {}).items():
        if not isinstance(val, dict):
            stub_props[key] = {"type": "string"}
            continue
        t = val.get("type")
        if isinstance(t, (str, list)): p = {"type": t}
        elif isinstance(val.get("enum"), list) and val["enum"]: p = {"type": _infer_json_type(val["enum"][0])}
        elif "oneOf" in val or "anyOf" in val:
            vs = [v for v in (val.get("oneOf") or val.get("anyOf") or ()) if isinstance(v, dict) and v.get("type") != "null"]
            vts = {_variant_type(v) for v in vs} - {None}
            p = {"type": ("number" if vts and vts <= {"integer", "number"} else "string") if vts <= _SCALAR_TYPES else "object"}
        else: p = {"type": "string"}
        if isinstance(val.get("enum"), list) and 1 <= len(val["enum"]) <= 12: p["enum"] = list(val["enum"])
        if p["type"] == "array":
            items = val.get("items") if isinstance(val.get("items"), dict) else None
            iprops = items.get("properties") if isinstance(items, dict) else None
            if isinstance(iprops, dict) and isinstance(iprops.get("kind"), dict):
                k_spec = {"type": "string"}
                if isinstance(iprops["kind"].get("enum"), list) and 1 <= len(iprops["kind"]["enum"]) <= 16:
                    k_spec["enum"] = list(iprops["kind"]["enum"])
                p["items"] = {"type": "object", "properties": {"kind": k_spec}, "required": ["kind"], "additionalProperties": True}
            else:
                item_t = items.get("type") if isinstance(items, dict) else None
                p["items"] = {"type": item_t if isinstance(item_t, str) else "object"}
        stub_props[key] = p
    stub_schema = {"type": "object", "properties": stub_props}
    req = [k for k in (src.get("required") or ()) if k in stub_props]
    if req: stub_schema["required"] = req
    if not stub_props: stub_schema["additionalProperties"] = True
    desc = (tool.get("description") or "").strip()
    if len(desc) > max_desc: desc = desc[: max_desc - 1].rstrip() + "…"
    out = {"name": tool["name"], "description": desc, "inputSchema": stub_schema}
    if "annotations" in tool: out["annotations"] = dict(tool["annotations"])
    return out


def preserve_compact_descriptions(schema, *, max_len=_MAX_DESC_CHARS, root=True):
    """Sanitize MCP schema prose while preserving concise parameter hints/units."""
    if isinstance(schema, list): return [preserve_compact_descriptions(v, max_len=max_len, root=False) for v in schema]
    if not isinstance(schema, dict): return schema
    out = {}
    for k, v in schema.items():
        if k == "title" and not root: continue
        if k == "description" and not root and isinstance(v, str):
            trimmed = " ".join(v.split())
            if trimmed: out[k] = trimmed if len(trimmed) <= max_len else trimmed[: max_len - 1].rstrip() + "…"
            continue
        out[k] = preserve_compact_descriptions(v, max_len=max_len, root=False)
    return out


def _reject_const(token): raise ValueError("non-finite JSON constant %r" % (token,))

def _str_accepts(value, v):
    if "const" in v: return value == v["const"]
    if isinstance(v.get("enum"), list): return value in v["enum"]
    return re.search(v["pattern"], value) is not None if isinstance(v.get("pattern"), str) else True

def _all_finite(obj):
    if isinstance(obj, float): return math.isfinite(obj)
    if isinstance(obj, list): return all(_all_finite(x) for x in obj)
    if isinstance(obj, dict): return all(_all_finite(v) for v in obj.values())
    return True

def _coerce_str_value(value, schema, defs=None):
    if not isinstance(schema, dict) or not isinstance(value, str): return False, value
    variants = _flatten_union_variants(schema, defs or {})
    if not variants: return False, value
    kinds, has_str_branch = set(), False
    for v in variants:
        vts = _variant_types(v)
        if not vts: return False, value
        if "string" in vts:
            has_str_branch = True
            if _str_accepts(value, v): return False, value
        kinds.update(k for k in vts if k in _JSON_TYPES)
    if not kinds: return False, value
    if not has_str_branch:
        if value in ("True", "False") and "boolean" in kinds: return True, value == "True"
        if value == "None" and "null" in kinds: return True, None
    try:
        decoded = json.loads(value, parse_constant=_reject_const)
        if not _all_finite(decoded): return False, value
    except (ValueError, RecursionError): return False, value
    return (True, decoded) if any(_JSON_TYPES[k](decoded) for k in kinds) else (False, value)

def _discriminators_match(mapping, v, defs):
    req = v.get("required") or ()
    for pk, raw_pv in (v.get("properties") or {}).items():
        pv = _resolve_ref(raw_pv, defs)
        if not isinstance(pv, dict): continue
        if "const" in pv and (pk not in mapping or mapping[pk] != pv["const"]): return False
        if "const" not in pv and isinstance(pv.get("enum"), list) and pk in req and (pk not in mapping or mapping[pk] not in pv["enum"]): return False
    return True

def _select_object_schema(mapping, schema, defs):
    node = _resolve_ref(schema, defs)
    if not isinstance(node, dict): return {}, None
    props, extra = dict(node.get("properties") or {}), None
    def _merge(src):
        nonlocal extra
        if isinstance(src.get("properties"), dict): props.update(src["properties"])
        if extra is None and isinstance(src.get("additionalProperties"), dict): extra = src["additionalProperties"]
    if isinstance(node.get("additionalProperties"), dict): extra = node["additionalProperties"]
    for sub in (node.get("allOf") or ()):
        sub = _resolve_ref(sub, defs)
        if isinstance(sub, dict): _merge(sub)
    union = node.get("oneOf") or node.get("anyOf")
    if isinstance(union, list) and union:
        flat = [v for raw in union for v in _flatten_union_variants(raw, defs)]
        variants = [v for v in flat if isinstance(v, dict) and (isinstance(v.get("properties"), dict) or isinstance(v.get("additionalProperties"), dict) or "object" in _variant_types(v))]
        if len(variants) == 1: _merge(variants[0])
        elif len(variants) > 1:
            chosen = [v for v in variants if _discriminators_match(mapping, v, defs)] or variants
            if len(chosen) > 1:
                narrowed = [v for v in chosen if all(rk in mapping for rk in (v.get("required") or ()))
                            and (v.get("additionalProperties") is not False or set(mapping) <= set(v.get("properties") or ()))]
                if narrowed: chosen = narrowed
            if len(chosen) == 1: _merge(chosen[0])
            else:
                by_key = {}
                for v in chosen:
                    for pk, pv in (v.get("properties") or {}).items():
                        if isinstance(pv, dict): by_key.setdefault(pk, []).append(pv)
                for pk, pvs in by_key.items(): props[pk] = pvs[0] if len(pvs) == 1 else {"oneOf": pvs}
    return props, extra

def _select_array_items(schema, defs):
    items = [v["items"] for v in _flatten_union_variants(schema, defs) if isinstance(v.get("items"), dict)]
    return items[0] if len(items) == 1 else ({"oneOf": items} if len(items) > 1 else None)

def _fast_coercion_enabled():
    from . import perf_flags
    return perf_flags.p1_zero_lifecycle()

def _is_numeric_list(value, max_depth=3):
    if type(value) is not list: return False
    if not value: return True
    first = value[0]
    if type(first) in _NUM_SCALAR_TYPES: return all(type(x) in _NUM_SCALAR_TYPES for x in value)
    if type(first) is list and max_depth > 1:
        if first and type(first[0]) in _NUM_SCALAR_TYPES:
            return all(type(r) is list and all(type(x) in _NUM_SCALAR_TYPES for x in r) for r in value)
        return all(_is_numeric_list(r, max_depth - 1) for r in value)
    return False

@contextlib.contextmanager
def skip_double_coercion(name, arguments=None):
    """Mark ``name`` already coerced on this thread so nested dispatch skips redundant re-coercion."""
    ok = isinstance(name, str) and (name != "angelo_scene_program" or arguments is None or (isinstance(arguments, dict) and isinstance(arguments.get("operations"), list)))
    prev = getattr(_COERCED_TLS, "tool", None)
    if ok: _COERCED_TLS.tool = name
    try: yield
    finally: _COERCED_TLS.tool = prev

def _coerce_value(value, schema, defs, warnings, path, depth=0, *, fast_arrays=False):
    if depth > 16 or not isinstance(schema, dict): return value
    if isinstance(value, str):
        changed, decoded = _coerce_str_value(value, schema, defs)
        if changed: warnings.append("coerced %s from string %r to %s" % (path, value[:24], type(decoded).__name__)); value = decoded
    if isinstance(value, dict):
        props, extra = _select_object_schema(value, schema, defs)
        if props or extra is not None:
            return _coerce_mapping(value, props, warnings, "%s." % path if path else "", defs=defs, extra_schema=extra, depth=depth + 1, fast_arrays=fast_arrays)
    elif isinstance(value, list):
        item_schema = _select_array_items(schema, defs)
        if isinstance(item_schema, dict):
            return [_coerce_value(it, item_schema, defs, warnings, "%s[%d]" % (path, i), depth + 1, fast_arrays=fast_arrays) for i, it in enumerate(value)]
    return value

def _coerce_mapping(mapping, properties, warnings, prefix="", *, defs=None, extra_schema=None, skip_keys=(), depth=0, fast_arrays=False):
    coerced, defs = dict(mapping), defs or {}
    for key, value in mapping.items():
        if key in skip_keys or (fast_arrays and key in _FAST_NUMERIC_ARRAY_KEYS and _is_numeric_list(value)): continue
        schema = properties.get(key)
        if not isinstance(schema, dict): schema = extra_schema if isinstance(extra_schema, dict) else None
        if schema is not None: coerced[key] = _coerce_value(value, schema, defs, warnings, "%s%s" % (prefix, key), depth, fast_arrays=fast_arrays)
    return coerced

def coerce_direct_arguments(name, arguments, tool_map, *, already_coerced=False):
    """Recursively coerce unambiguous stringified JSON arguments across all direct/MCP runtimes."""
    if not isinstance(arguments, dict) or name not in tool_map: return arguments, []
    fast = _fast_coercion_enabled()
    if fast and (already_coerced or getattr(_COERCED_TLS, "tool", None) == name): return arguments, []
    root_schema = tool_map[name].get("inputSchema") or {}
    root_defs, warnings = root_schema.get("$defs") or {}, []
    if name != "angelo_scene_program":
        return _coerce_value(arguments, root_schema, root_defs, warnings, "", fast_arrays=fast), warnings
    props, extra = _select_object_schema(arguments, root_schema, root_defs)
    coerced = _coerce_mapping(arguments, props, warnings, defs=root_defs, extra_schema=extra, skip_keys=("operations",), fast_arrays=fast)
    if isinstance(coerced.get("operations"), str):
        coerced["operations"] = _coerce_value(coerced["operations"], {"type": "array"}, {}, warnings, "operations", fast_arrays=fast)
    if isinstance(coerced.get("operations"), list):
        from . import action_schemas as _as
        new_ops = []
        for idx, op in enumerate(coerced["operations"]):
            if isinstance(op, str): op = _coerce_value(op, {"type": "object"}, {}, warnings, "operations[%d]" % idx, fast_arrays=fast)
            if not isinstance(op, dict): new_ops.append(op); continue
            patched = dict(op)
            if "parameters" not in patched:
                patched["parameters"] = {}; warnings.append("defaulted operations[%d].parameters to {}" % idx)
            elif isinstance(patched["parameters"], str):
                patched["parameters"] = _coerce_value(patched["parameters"], {"type": "object"}, {}, warnings, "operations[%d].parameters" % idx, fast_arrays=fast)
            op_schema = _as.OPERATION_SCHEMAS.get(patched.get("kind")) if isinstance(patched.get("kind"), str) else None
            if isinstance(op_schema, dict):
                op_props, op_defs = op_schema.get("properties") or {}, op_schema.get("$defs") or {}
                if isinstance(patched.get("target"), str) and isinstance(op_props.get("target"), dict):
                    patched["target"] = _coerce_value(patched["target"], op_props["target"], op_defs, warnings, "operations[%d].target" % idx, fast_arrays=fast)
                p_schema = op_props.get("parameters")
                if isinstance(patched.get("parameters"), dict) and isinstance(p_schema, dict):
                    patched["parameters"] = _coerce_value(patched["parameters"], p_schema, op_defs, warnings, "operations[%d].parameters" % idx, fast_arrays=fast)
            new_ops.append(patched)
        coerced["operations"] = new_ops
    return coerced, warnings


def coerce_codex_call(params):
    """Return ``params`` with direct Angelo tool arguments recursively coerced for Codex / Gemini API dispatch."""
    if not isinstance(params, dict): return params
    from . import tool_specs
    if params.get("namespace") not in (None, tool_specs.CODEX_DEFERRED_NAMESPACE): return params
    tool, arguments = params.get("tool"), params.get("arguments")
    if not isinstance(tool, str) or not isinstance(arguments, dict) or tool not in tool_specs.TOOL_MAP: return params
    coerced, warnings = coerce_direct_arguments(tool, arguments, tool_specs.TOOL_MAP)
    return dict(params, arguments=coerced) if warnings else params


def gemini_api_instructions(base, allowed=None):
    """Upgrade ``gemini_api`` thread instructions with Tier-0 routing and the Two-Tier Signature Card."""
    from . import action_signature_card, codex_text, plan_schema, tier0_surface
    has_program = allowed is None or "angelo_scene_program" in allowed
    routing = "\n" + tier0_surface.compact_routing_card(include_mcp=False) + "\n" if has_program else ""
    if codex_text.CODEX_DEFERRED_GUIDANCE in base:
        base = base.replace(codex_text.CODEX_DEFERRED_GUIDANCE, routing, 1)
    elif routing and "Tool routing (choose the single matching tool" not in base:
        marker = "\nProgram reference ("
        base = base.replace(marker, routing + marker, 1) if marker in base else base + routing
    return re.sub(
        r'^Other action kinds \(angelo_agent_capabilities \{family:"ACTIONS",names:\[\.\.\.\]\}\): [^\n]*$',
        lambda _m: action_signature_card.render_compact_codex_card(plan_schema.CODEX_REFERENCE_ACTIONS),
        base, count=1, flags=re.MULTILINE,
    )
