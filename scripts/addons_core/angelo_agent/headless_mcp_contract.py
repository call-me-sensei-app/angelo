# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Cross-Platform Headless MCP Contract & 3-Tier Derived Discovery (NO_NUMPY_OK).

Single source of truth shared by:
* Desktop/local MCP server (``external_mcp.py --mode headless`` / ``ANGELO_MCP_MODE=headless``);
* Remote/cloud ``angelo-server`` MCP bridge (``scripts/angelo/angelo_server_mcp.py --mode unified``);
* Tool scope enforcement (``TOOL_ACTS_ON``) preventing wrong-document GUI leaks while a background
  session is open;
* 3-tier derived schema discovery (Tier-1 core signature card returned once on ``angelo_open_file``,
  Tier-2 batch ``kinds=[...]`` compact signatures <= 600 B/kind, Tier-3 bounded <= 6 KB error schemas).

Pure standard library + Angelo spec modules only; no ``bpy``.
"""

import copy
import functools
import json

from .blender_release import RELEASE
from . import action_signature_card, agent_discovery_guides, mcp_tool_routing, measure_tool_spec, query_tool_spec, studio_profiles, view_spec
from .job_spec import FORMATS as JOB_FORMATS

# Canonical 12-tool unified headless surface (100% live in zero-UI background & angelo-server; <= 8 KB JSON).
HEADLESS_TOOL_NAMES = (
    "angelo_open_file",
    "angelo_file_status",
    "angelo_close_file",
    "angelo_query",
    "angelo_measure",
    "angelo_view",
    "angelo_scene_program",
    "angelo_action_catalog_search",
    "angelo_call_tool",
    "angelo_job_start",
    "angelo_import_file",
    "angelo_export_file",
)
HEADLESS_TOOL_SET = frozenset(HEADLESS_TOOL_NAMES)

# Explicit tool-scope tags preventing silent wrong-document GUI fallthrough.
# "window": operates ONLY on Angelo's open desktop window (refused in --mode headless or while a background file is open).
# "hidden_control": hidden-window lifecycle controls (refused with not_available in --mode headless and background sessions).
# "lifecycle": opens/inspects/closes/imports/exports a headless/hidden file session.
# "discovery": pure local read-only schema/catalog lookup (no document).
# "parallel": parallel part workers (requires Angelo's desktop host).
# "session": direct typed 3D tools (route to open background file when active, else desktop window).
HIDDEN_CONTROL_TOOLS = frozenset({"angelo_show", "angelo_answer_approval"})
LIFECYCLE_TOOLS = frozenset({
    "angelo_open_file", "angelo_file_status", "angelo_close_file",
    "angelo_import_file", "angelo_export_file",
})
DISCOVERY_TOOLS = frozenset({"angelo_action_catalog_search", mcp_tool_routing.CALL_TOOL_NAME})
PARALLEL_TOOLS = frozenset({"angelo_part_open", "angelo_part_list", "angelo_part_merge", "angelo_part_close"})


@functools.lru_cache(maxsize=1)
def window_only_agent_tools():
    """Derive window-only agent tools directly from routing sets (never drifts from AGENT_NAMES)."""
    from . import external_mcp_tools
    non_window = (
        external_mcp_tools.DIRECT_NAMES
        | external_mcp_tools.PART_NAMES
        | LIFECYCLE_TOOLS
        | HIDDEN_CONTROL_TOOLS
        | DISCOVERY_TOOLS
    )
    return frozenset(external_mcp_tools.AGENT_NAMES - non_window)


def acts_on(tool_name):
    """Return document scope: 'discovery', 'lifecycle', 'hidden_control', 'window', 'parallel', or 'session'."""
    if tool_name in DISCOVERY_TOOLS:
        return "discovery"
    if tool_name in LIFECYCLE_TOOLS:
        return "lifecycle"
    if tool_name in HIDDEN_CONTROL_TOOLS:
        return "hidden_control"
    if tool_name in PARALLEL_TOOLS:
        return "parallel"
    if tool_name in window_only_agent_tools():
        return "window"
    return "session"


# ~28 highest-frequency core actions included in the Tier-1 signature card (~2.4 KB, derived live from OPERATION_SCHEMAS).
HEADLESS_CORE_CARD_KINDS = (
    "create_primitive",
    "mesh_from_data",
    "mesh_profile",
    "repeat",
    "generate",
    "scene_assemble",
    "transform",
    "transform_apply",
    "object_shade",
    "object_align",
    "object_join",
    "object_duplicate",
    "object_delete",
    "parent_set",
    "mesh_bevel",
    "mesh_boolean",
    "modifier_add",
    "modifier_configure",
    "modifier_apply",
    "material_principled",
    "material_pbr_setup",
    "material_assign",
    "node_graph_patch",
    "uv_smart_project",
    "camera_create",
    "light_create",
    "world_configure",
    "property_set",
    "asset_import",
    "asset_export",
)

MAX_HEADLESS_CATALOG_BYTES = 8192
MAX_HEADLESS_INSTRUCTIONS_BYTES = 1024
MAX_TIER2_KIND_BYTES = 600
MAX_TIER2_BATCH_KINDS = 16


def _short(text, limit=96):
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    sentence = clean.split(". ", 1)[0]
    if 16 <= len(sentence) <= limit:
        return sentence + "."
    return clean[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _strip_descriptions(node, *, root=True):
    """Ultra-lean schema projection keeping types, enums, bounds, and required fields while dropping prose."""
    if isinstance(node, list):
        return [_strip_descriptions(item, root=False) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if k in ("description", "title") and not root:
            continue
        if isinstance(v, (dict, list)):
            out[k] = _strip_descriptions(v, root=False)
        else:
            out[k] = v
    return out


_STUDIO_ENUM = list(studio_profiles.PROFILE_ORDER)

_HEADLESS_OPEN_FILE_SCHEMA = {
    "type": "object", "required": ["file"], "additionalProperties": False,
    "properties": {
        "file": {"type": "string"}, "mode": {"type": "string", "enum": ["background"]},
        "output": {"type": "string"}, "in_place": {"type": "boolean"}, "preview": {"type": "boolean"},
        "include_signatures": {"type": "boolean"},
        "studios": {"type": "array", "items": {"type": "string"}}, "profile": {"type": "string"},
    },
}

_HEADLESS_PROGRAM_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "mode": {"type": "string", "enum": ["APPLY", "VALIDATE"]},
        "file": {"type": "string"}, "script": {"type": "string"},
        "studios": {"type": "array", "items": {"type": "string"}}, "profile": {"type": "string"},
        "read_set": {"type": "array", "items": {"type": "object"}},
        "write_set": {"type": "array", "items": {"type": "object"}},
        "operations": {"type": "array", "items": {"type": "object"}},
        "programs": {"type": "array", "items": {"type": "object"}},
        "zones": {"type": "array", "items": {"type": "object"}}, "variants": {"type": "array", "items": {"type": "object"}},
        "expected_checks": {"type": "array", "items": {"type": "object"}},
        "export_glb": {"type": "string"}, "export_path": {"type": "string"},
        "post": {"type": "object"}, "on_error": {"type": "string", "enum": ["ABORT", "COMMIT_PREFIX", "SKIP"]},
        "detail": {"type": "string", "enum": ["delta", "summary", "full"]},
        "max_bytes": {"type": "integer"}, "restore_checkpoint": {"type": "string"},
        "rollback": {"type": "boolean"},
    },
}

_HEADLESS_JOB_START_SCHEMA = {
    "type": "object", "required": ["kind", "output"], "additionalProperties": False,
    "properties": {
        "kind": {"type": "string", "enum": ["RENDER_STILL"]},
        "file": {"type": "string"}, "output": {"type": "string"},
        "resolution": {"type": "array", "items": {"type": "integer"}},
        "samples": {"type": "integer"},
        "format": {"type": "string", "enum": [f for f in ("PNG", "JPEG", "OPEN_EXR", "SCENE") if f in JOB_FORMATS]},
        "frame_start": {"type": "integer"}, "minutes": {"type": "number"},
        "overwrite": {"type": "boolean"}, "attach_thumbnail": {"type": "boolean"},
    },
}

_HEADLESS_CATALOG_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "query": {"type": "string"}, "queries": {"type": "array", "items": {"type": "string"}},
        "kinds": {"type": "array", "items": {"type": "string"}},
        "studios": {"type": "array", "items": {"type": "string", "enum": _STUDIO_ENUM}}, "profile": {"type": "string"},
        "scope": {"type": "string", "enum": ["ACTION", "TOOL", "NODE_TYPE", "FEATURE"]},
        "family_index": {"type": "boolean"}, "category": {"type": "string"},
        "limit": {"type": "integer"}, "compact": {"type": "boolean"}, "include_schema": {"type": "boolean"},
    },
}

_HEADLESS_CALL_TOOL_SCHEMA = {
    "type": "object", "required": ["tool"], "additionalProperties": False,
    "properties": {"tool": {"type": "string"}, "arguments": {"type": "object"}},
}

_HEADLESS_DESCRIPTIONS = {
    "angelo_open_file": "Open .blend (auto-opens).",
    "angelo_file_status": "Active .blend status/rev.",
    "angelo_close_file": "Save & close .blend.",
    "angelo_query": "1-16 queries (handle/name).",
    "angelo_measure": "1-16 measures (handle/name).",
    "angelo_view": "Views: sheet, SILHOUETTE, isolate, diff, HOTSPOT.",
    "angelo_scene_program": "Run ops/.ang.json + export_glb/post.",
    "angelo_action_catalog_search": "Search actions/tools/FEATURE.",
    "angelo_call_tool": "Call tool from catalog_search.",
    "angelo_job_start": "Sync render (PNG/JPEG/EXR).",
    "angelo_import_file": "Import 3D/CAD.",
    "angelo_export_file": "Export 3D/CAD/engine.",
}


def _compact_prop(prop):
    """Project one real validator property into minimal faithful JSON Schema (exact types & enums)."""
    clean = _strip_descriptions(copy.deepcopy(prop), root=False)
    if not isinstance(clean, dict):
        return clean
    for drop in ("default", "pattern", "minLength", "maxLength", "minimum", "maximum", "uniqueItems", "minItems", "maxItems"):
        clean.pop(drop, None)
    if clean.get("type") == "array" and isinstance(clean.get("items"), dict):
        it = clean["items"]
        clean["items"] = {"type": it.get("type", "object")} if "enum" not in it else {"type": it.get("type", "string"), "enum": it["enum"]}
    return clean


def _headless_query_schema():
    raw = query_tool_spec.QUERY_TOOLS[0]["inputSchema"]
    q_arr = raw["properties"]["queries"]
    real = q_arr["items"]["properties"]
    keep = ("kind", "target", "targets", "pattern", "path", "node_type", "limit", "fields", "verbose", "ref", "against")
    return {
        "type": "object",
        "properties": {
            "queries": {
                "type": "array",
                "items": {"type": "object", "properties": {k: _compact_prop(real[k]) for k in keep if k in real},
                          "required": list(q_arr["items"]["required"])},
            },
            "detail": {"type": "string", "enum": ["delta", "full"]},
            "max_bytes": {"type": "integer"},
        },
        "required": list(raw["required"]),
    }


def _headless_measure_schema():
    raw = measure_tool_spec.MEASURE_TOOLS[0]["inputSchema"]
    m_arr = raw["properties"]["measurements"]
    real = m_arr["items"]["properties"]
    keep = ("kind", "target", "target_b", "targets", "space", "assert_op", "assert_value")
    return {
        "type": "object",
        "properties": {"measurements": {
            "type": "array",
            "items": {"type": "object", "properties": {k: _compact_prop(real[k]) for k in keep if k in real},
                      "required": list(m_arr["items"]["required"])},
        }},
        "required": list(raw["required"]),
    }


def _headless_view_schema():
    raw = view_spec.VIEW_TOOLS[0]["inputSchema"]
    real = raw["properties"]
    props = {}
    for k in ("views", "shading", "targets", "resolution", "frame", "annotate", "crop", "sheet", "isolate", "against"):
        if k not in real:
            continue
        props[k] = ({"type": "array", "items": {}} if k == "views"
                    else {"type": ["string", "object"]} if k in ("crop", "against")
                    else _compact_prop(real[k]))
    return {"type": "object", "properties": props, "required": list(raw["required"])}


def build_headless_mcp_tools(all_tools_by_name):
    """Build the canonical 12-tool headless MCP tool list (<= 8 KB JSON, 100% live in background & server)."""
    from . import perf_flags
    apvm_on, zl_on = perf_flags.p1_apvm(), perf_flags.p1_zero_lifecycle()
    out = []
    for name in HEADLESS_TOOL_NAMES:
        base = all_tools_by_name.get(name)
        if base is None and name == mcp_tool_routing.CALL_TOOL_NAME:
            base = {"name": name, "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True}}
        if base is None:
            continue
        if name == "angelo_open_file": schema = copy.deepcopy(_HEADLESS_OPEN_FILE_SCHEMA)
        elif name == "angelo_query": schema = _headless_query_schema()
        elif name == "angelo_measure": schema = _headless_measure_schema()
        elif name == "angelo_view": schema = _headless_view_schema()
        elif name == "angelo_scene_program":
            schema = copy.deepcopy(_HEADLESS_PROGRAM_SCHEMA)
            if apvm_on:
                schema["properties"]["script"] = {"type": "string"}
            else: schema["properties"].pop("script", None)
            if not zl_on:
                schema["properties"].pop("studios", None); schema["properties"].pop("profile", None)
            if not perf_flags.mars_mycelium(): schema["properties"].pop("zones", None)
            if not perf_flags.mars_hydra(): schema["properties"].pop("variants", None)
        elif name == "angelo_job_start":
            schema = copy.deepcopy(_HEADLESS_JOB_START_SCHEMA)
            if not zl_on: schema["properties"].pop("file", None)
        elif name == "angelo_action_catalog_search": schema = copy.deepcopy(_HEADLESS_CATALOG_SCHEMA)
        elif name == mcp_tool_routing.CALL_TOOL_NAME: schema = copy.deepcopy(_HEADLESS_CALL_TOOL_SCHEMA)
        else:
            schema = _strip_descriptions(copy.deepcopy(base.get("inputSchema") or {}), root=True)
            if isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
                schema["properties"].pop("part", None)
        desc = _HEADLESS_DESCRIPTIONS.get(name) or base.get("description", "")
        if name == "angelo_scene_program" and apvm_on:
            desc = "Run DSL/zones/ops + export_glb/post."
        entry = {"name": name, "description": _short(desc, limit=96), "inputSchema": schema}
        if isinstance(base.get("annotations"), dict):
            ann = dict(base["annotations"])
            if ann.get("readOnlyHint"):
                ann.pop("destructiveHint", None)
            entry["annotations"] = ann
        out.append(entry)
    return out


def build_headless_manifest_standalone():
    """Build the 12-tool headless catalog + instructions without importing ``action_schemas`` or ``tool_specs``."""
    from .external_mcp_hidden_tools import HIDDEN_TOOLS
    base_by_name = {t["name"]: t for t in HIDDEN_TOOLS}
    base_by_name["angelo_query"] = query_tool_spec.QUERY_TOOLS[0]
    base_by_name["angelo_measure"] = measure_tool_spec.MEASURE_TOOLS[0]
    base_by_name["angelo_view"] = view_spec.VIEW_TOOLS[0]
    base_by_name["angelo_scene_program"] = {"name": "angelo_scene_program", "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}}
    base_by_name["angelo_job_start"] = {"name": "angelo_job_start", "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False}}
    base_by_name["angelo_action_catalog_search"] = {"name": "angelo_action_catalog_search", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}
    base_by_name[mcp_tool_routing.CALL_TOOL_NAME] = {"name": mcp_tool_routing.CALL_TOOL_NAME, "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True}}
    return {"tools": build_headless_mcp_tools(base_by_name), "instructions": build_headless_instructions()}


def build_headless_instructions():
    """Return concise (< 1 KB) instructions derived live from specs and studio guides."""
    from . import perf_flags
    apvm_on, zl_on = perf_flags.p1_apvm(), perf_flags.p1_zero_lifecycle()
    open_l = (
        "1. Skip open_file/close_file for new scenes (blank auto-opens; file:'x.blend' for existing .blend).\n"
        if zl_on else
        "1. open_file(file,studios?:[cad,anime,environment,lookdev,rig_anim,vfx,arch_bim,game_dev,subd_sculpt]) -> cards.\n")
    prog_l = (
        "2. 1-call build: scene_program(script|ops|zones,export_glb='x.glb',on_error,detail=delta) — DSL: box/cyl/sphere/cone/torus/mesh, "
        "a-b|a+b, .at/.rot/.scale/.bevel/.mat, camera/light/sky/cycles, deliver(glb=,renders=[shot()]).\n"
        if apvm_on else
        "2. 1-call build: scene_program(ops|programs|file:.ang.json,export_glb,post:{measure,assert,export,render},on_error,detail=delta).\n")
    return (f"Angelo (Blender {RELEASE}, {len(HEADLESS_TOOL_NAMES)} headless tools, 3-OS).\n"
            f"{agent_discovery_guides.HEADLESS_STUDIO_LINE}\n{open_l}{prog_l}"
            "3. Inline QA: scene_program returns mesh_summary(name,handle,verts,tris,bbox,watertight,volume); render/view only if visual check asked.\n"
            "4. Discover all 319+ actions/tools: catalog_search(family_index=true|studios=[...]|kinds|scope=TOOL|FEATURE), "
            "run unlisted tools via angelo_call_tool, guides: angelo://guides/beyond-blender.")


@functools.lru_cache(maxsize=8)
def _cached_core_signature_card(kinds_key, apvm_on, zl_on, tg_on):
    from . import action_schemas, studio_profiles
    op_schemas = action_schemas.OPERATION_SCHEMAS
    create_kinds, scene_kinds, dual_kinds = action_signature_card._target_sets()
    lines = ["Core ops ({kind,target:o<n>|$alias|null,parameters}; studios:[...]):"]
    for kind in HEADLESS_CORE_CARD_KINDS:
        schema = op_schemas.get(kind)
        if schema is None:
            continue
        tag = action_signature_card._target_tag_for(kind, create_kinds, scene_kinds, dual_kinds)
        mp = 5 if kind == "create_primitive" else (4 if kind in ("mesh_boolean", "material_principled", "asset_export") else 3)
        lines.append(action_signature_card.format_action_signature(
            kind, schema, target_tag=tag, max_params=mp, max_enums=3, sep=",",
        ))
    if apvm_on:
        lines.append(
            "FAST DSL (scene_program(script|zones|variants)): box/cyl/cone/sphere/torus/plane/mesh/gear_mesh/lathe_mesh/arch_mesh/tube_mesh, "
            "sdf_*/smooth_union, a-b|a+b|a&b, .at/.rot/.scale/.bevel/.shade/.mat, grove/vine/vault_use/auto_camera/fit_mat/tree/anime_*/weather/op, "
            "camera/light/sky/cycles/measure/assert_check/deliver(glb=,renders=[shot()]). post:{measure,assert,export,render}."
        )
    else:
        lines.append(
            "post:{measure:[{kind:'DIMENSIONS'|'BOUNDS'|'VOLUME'|'MANIFOLD',target:'$a'}],"
            "assert:[{kind:'watertight'}],export:{output:'x.glb',overwrite:true},"
            "render:{output:'x.png',resolution:[1024,768],samples:64}}."
        )
    tips = (
        "Tips: studios>mesh_from_data; light.settings={light_type,energy,color,size}; camera auto-active; "
        "GPU:{'render.engine':'CYCLES','cycles.device':'GPU'}; SETTINGS:no target."
        if apvm_on else
        "Tips: studios(treegen_studio,anime_*,weathering_ops,repeat)>mesh_from_data; "
        "light.settings={light_type,energy,color,size}; camera auto-active; "
        "node_graph_patch steps:[add/set/link/layout]; GPU:{'render.engine':'CYCLES','cycles.device':'GPU'}; SETTINGS:no target."
    )
    if tg_on:
        tips += " treegen_studio: alias,location,rotation_deg,scale,detail:PROXY|LOW|SCENE|HERO."
    lines.append(tips)
    lines.append(studio_profiles.PROFILE_INDEX_LINE)
    lines.append(agent_discovery_guides.HEADLESS_CARD_STUDIO_FOOTER)
    return "\n".join(lines)


def build_core_signature_card():
    """Tier-1 derived core signature card (~3.5 KB), returned once in ``angelo_open_file``."""
    from . import action_schemas, perf_flags
    return _cached_core_signature_card(
        tuple(sorted(action_schemas.OPERATION_SCHEMAS.keys())),
        perf_flags.p1_apvm(), perf_flags.p1_zero_lifecycle(), perf_flags.p1_treegen_tiers(),
    )


def compact_kind_signature_entry(kind):
    """Build one compact <= 600 B auto-derived signature record for ``kind`` (Tier-2 lookup)."""
    from . import action_schemas
    op_schema = action_schemas.OPERATION_SCHEMAS.get(kind)
    if op_schema is None:
        return None
    create_kinds, scene_kinds, dual_kinds = action_signature_card._target_sets()
    tag = action_signature_card._target_tag_for(kind, create_kinds, scene_kinds, dual_kinds)
    p_props, p_req, defs = action_signature_card._param_object(op_schema)
    prio = action_signature_card._PRIORITY_PARAMS.get(kind, ())
    prio_rank = {k: i for i, k in enumerate(prio)}
    ordered = sorted(p_props.keys(), key=lambda k: (k not in p_req, prio_rank.get(k, len(prio)), k not in action_signature_card.DISCRIMINATOR_PARAMS, k))
    req_list = sorted(p_req)
    sig = action_signature_card.format_action_signature(kind, op_schema, target_tag=tag, max_params=6, max_enums=4, sep=", ")

    def _entry_bytes(s, p_map, trunc):
        obj = {"kind": kind, "target": tag, "required": req_list, "signature": s, "params": p_map}
        if trunc > 0: obj["truncated_params"] = trunc
        return len(json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("utf-8"))

    # Reserve budget for required discriminator enums + priority params before letting `sig` crowd them out.
    if _entry_bytes(sig, {}, len(ordered)) > MAX_TIER2_KIND_BYTES - 360:
        sig = action_signature_card.format_action_signature(kind, op_schema, target_tag=tag, max_params=4, max_enums=3, sep=",", full_discriminators=False)
    if _entry_bytes(sig, {}, len(ordered)) > MAX_TIER2_KIND_BYTES - 380:
        sig = action_signature_card.format_action_signature(kind, op_schema, target_tag=tag, max_params=2, max_enums=2, sep=",", full_discriminators=False)
    if _entry_bytes(sig, {}, len(ordered)) > MAX_TIER2_KIND_BYTES:
        sig = sig[:max(48, MAX_TIER2_KIND_BYTES - _entry_bytes("", {}, len(ordered)) - 4)]
        while _entry_bytes(sig + "…", {}, len(ordered)) > MAX_TIER2_KIND_BYTES and len(sig) > 48: sig = sig[:-1]
        sig += "…"

    params_compact = {}
    for idx, key in enumerate(ordered):
        is_disc = key in p_req or key in action_signature_card.DISCRIMINATOR_PARAMS
        t_str = action_signature_card._short_type(p_props[key], defs, max_enums=5, full_enum=is_disc)
        if is_disc and len(t_str.encode("utf-8")) > 200:
            t_str = action_signature_card.compact_enum_summary(kind, key, p_props[key]) or t_str
        candidate, remaining = dict(params_compact, **{key: t_str}), len(ordered) - (idx + 1)
        if _entry_bytes(sig, candidate, remaining) > MAX_TIER2_KIND_BYTES:
            if not is_disc and len(t_str) > 64:
                candidate = dict(params_compact, **{key: t_str[:63] + "…"})
                if _entry_bytes(sig, candidate, remaining) <= MAX_TIER2_KIND_BYTES: params_compact = candidate; continue
            if is_disc:
                proj = action_signature_card.compact_enum_summary(kind, key, p_props[key], max_bytes=120)
                if proj:
                    candidate = dict(params_compact, **{key: proj})
                    if _entry_bytes(sig, candidate, remaining) <= MAX_TIER2_KIND_BYTES: params_compact = candidate; continue
                shrunk = sig[:max(36, MAX_TIER2_KIND_BYTES - _entry_bytes("", candidate, remaining) - 4)]
                while _entry_bytes(shrunk + "…", candidate, remaining) > MAX_TIER2_KIND_BYTES and len(shrunk) > 36: shrunk = shrunk[:-1]
                if _entry_bytes(shrunk + "…", candidate, remaining) <= MAX_TIER2_KIND_BYTES:
                    sig, params_compact = shrunk + "…", candidate; continue
            break
        params_compact = candidate
    entry = {"kind": kind, "target": tag, "required": req_list, "signature": sig, "params": params_compact}
    if len(params_compact) < len(ordered): entry["truncated_params"] = len(ordered) - len(params_compact)
    return entry


def compact_kind_signatures(kinds):
    """Tier-2 batch lookup: return compact <= 600 B auto-derived signatures for 1-16 exact action kinds."""
    from . import action_schemas
    import difflib
    all_kinds, matches, missing, seen = sorted(action_schemas.OPERATION_SCHEMAS.keys()), [], [], set()
    for raw in kinds[:MAX_TIER2_BATCH_KINDS]:
        k = str(raw or "").strip()
        if not k or k in seen: continue
        seen.add(k)
        entry = compact_kind_signature_entry(k)
        if entry is not None: matches.append(entry)
        else:
            close = difflib.get_close_matches(k, all_kinds, n=3, cutoff=0.45)
            missing.append({"kind": k, **({"suggestions": close} if close else {})})
    out = {"ok": True, "scope": "ACTION", "compact": True, "total_actions": len(all_kinds), "matches": matches}
    if missing: out["missing"] = missing
    return out
