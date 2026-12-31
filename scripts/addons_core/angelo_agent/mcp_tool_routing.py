# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-source mode-aware MCP tool routing, ``angelo_call_tool`` contract, and discovery filtering (NO_NUMPY_OK).

Ensures external MCP clients never lose access to mode-supported Angelo tools when ``tools/list`` returns a
compact/deferred/headless subset while keeping first-call latency, security confinement, and byte budgets tight.
Pure standard library + lazy Angelo imports only; zero ``bpy`` or ``numpy``.
"""

import copy
import functools
import json
import os
from pathlib import Path
import re
import sys

CALL_TOOL_NAME = "angelo_call_tool"
_VALID_TOOL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,95}$")

CALL_TOOL_SCHEMA = {
    "type": "object",
    "required": ["tool"],
    "additionalProperties": False,
    "properties": {
        "tool": {"type": "string"},
        "arguments": {"type": "object"},
    },
}

# Remote angelo-server tools callable through angelo_call_tool in --mode unified.
# Excludes angelo_server_session_chat because unified sessions open with agent=False.
UNIFIED_SERVER_EXTRA_TOOLS = frozenset({
    "angelo_server_health",
    "angelo_server_upload",
    "angelo_server_download",
    "angelo_server_run",
    "angelo_server_submit_job",
    "angelo_server_job_status",
    "angelo_server_job_cancel",
    "angelo_server_recook",
    "angelo_server_session_manage",
    "angelo_server_conform",
    "angelo_server_frame_store",
})

UNIFIED_SERVER_SESSION_TOOLS = frozenset({"angelo_server_session_manage"})

# Server-worker session tools handled by server_worker_session.op_session_tool beyond worker_tools().
SERVER_SESSION_EXTRA_SPECS = (
    {"name": "angelo_blockout_video", "description": "Render synchronized 5-pass blockout reference video on angelo-server.",
     "inputSchema": {"type": "object", "properties": {"output_dir": {"type": "string"}, "frames": {"type": "integer"}}, "additionalProperties": True},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_cloth_sim", "description": "Run headless cloth simulation on the active angelo-server session.",
     "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}, "frames": {"type": "integer"}}, "additionalProperties": True},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_mesh_to_hair", "description": "Convert mesh geometry to hair curves/groom on the active angelo-server session.",
     "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}}, "additionalProperties": True},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_batch_rig_export", "description": "Run headless rig binding and batch export on the active angelo-server session.",
     "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}}, "additionalProperties": True},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
)
SERVER_SESSION_EXTRA_NAMES = frozenset(t["name"] for t in SERVER_SESSION_EXTRA_SPECS)

_HEADLESS_REDIRECT_PREFIXES = (
    ("angelo_sculpt_", "Interactive sculpt tools require Angelo's window; use angelo_scene_program with sculpt_layer_ops, char_proportion_sculpt, or subd_cage_ops (catalog_search(query='sculpt', scope='ACTION'))."),
    ("angelo_rig_hand_", "Interactive hand-rigging tools require Angelo's window; use angelo_scene_program with hand_grab_prop, bone_set, ik_setup, or rig_anim_studio_ops."),
    ("angelo_library_", "Angelo Library browsing requires Angelo's window; use angelo_import_file or angelo_scene_program(operations=[{kind:'asset_import'}])."),
    ("angelo_part_", "Parallel desktop part workers require Angelo's window; use angelo_scene_program(zones=[...]) or programs=[...] in headless mode."),
    ("angelo_engine_link", "Live desktop engine link requires Angelo's window; use angelo_scene_program with engine_asset_link or vat_livelink_ops."),
)

_HEADLESS_REDIRECT_EXACT = {
    "angelo_inspect_sculpt": _HEADLESS_REDIRECT_PREFIXES[0][1],
    "angelo_prepare_sculpt": _HEADLESS_REDIRECT_PREFIXES[0][1],
    "angelo_engine_export": "Use angelo_export_file(target='ROBLOX'|'GODOT'|'UNITY'|'UNREAL') or angelo_scene_program(operations=[{kind:'game_ready_pipeline'|'game_preflight_export'}]).",
    "angelo_engine_fix": "Use angelo_scene_program(operations=[{kind:'game_ready_pipeline'|'scene_hygiene_ops'}]) or angelo_export_file(target=...).",
    "angelo_web_export": "Use angelo_export_file(format='GLB') or angelo_scene_program(export_glb='out.glb').",
    "angelo_web_preview": "Use angelo_open_file(preview=true) for a live Three.js browser preview or angelo_export_file(format='GLB').",
    "angelo_inspect_preview": "PREVIEW staging requires Angelo's window; in headless mode use angelo_scene_program(mode='APPLY', rollback=true) for dry-run checks.",
    "angelo_accept_preview": "PREVIEW staging requires Angelo's window; headless angelo_scene_program applies directly with mode='APPLY'.",
    "angelo_discard_preview": "PREVIEW staging requires Angelo's window; headless angelo_scene_program supports rollback=true dry runs.",
    "angelo_job_cancel": "Background RENDER_STILL runs synchronously; on angelo-server use angelo_call_tool(tool='angelo_server_job_cancel', arguments={job_id:...}).",
    "angelo_attachment_file": "Use angelo_import_file or angelo_scene_program(operations=[{kind:'asset_import'}]) to load external files in headless mode.",
    "angelo_context_folder": "Context folders belong to Angelo's desktop window; pass explicit file paths to angelo_open_file or angelo_import_file.",
    "angelo_download": "Direct web downloads require Angelo's approval card; download locally and pass the file to angelo_import_file.",
    "angelo_memory_read": "Chat project memory requires Angelo's desktop chat; inspect scene state directly with angelo_query.",
    "angelo_script": "Chat script history requires Angelo's desktop chat; use angelo_scene_program operations or .ang.json files.",
}

_LEGACY_REDIRECT_EXACT = {
    "angelo_open_file": "In server legacy mode use angelo_server_session_create (with optional upload_id from angelo_server_upload).",
    "angelo_close_file": "In server legacy mode use angelo_server_session_close (after angelo_server_session_export if saving).",
    "angelo_file_status": "In server legacy mode use angelo_server_session_manage(action='status', session_id=...).",
    "angelo_import_file": "In server legacy mode upload via angelo_server_upload, then call angelo_server_session_tool(tool='angelo_import_file', arguments={upload_id:...}).",
    "angelo_export_file": "In server legacy mode use angelo_server_session_export (and angelo_server_download).",
    "angelo_engine_export": "In server legacy mode use angelo_server_session_export(target='ROBLOX'|'GODOT'|'UNITY'|'UNREAL').",
    "angelo_web_export": "In server legacy mode use angelo_server_session_export(export_format='GLB').",
    "angelo_web_preview": "In server legacy mode pass preview=true on angelo_server_session_create.",
    "angelo_job_cancel": "In server legacy mode use angelo_server_job_cancel(job_id=...).",
    "angelo_inspect_sculpt": "Interactive sculpt tools require Angelo's window; use angelo_server_session_tool(tool='angelo_scene_program', ...) with sculpt_layer_ops or subd_cage_ops.",
    "angelo_prepare_sculpt": "Interactive sculpt tools require Angelo's window; use angelo_server_session_tool(tool='angelo_scene_program', ...) with sculpt_layer_ops or subd_cage_ops.",
    "angelo_execute_python": "Unreviewed Python is disabled on angelo-server; use angelo_server_session_tool(tool='angelo_scene_program', ...) or angelo_server_run.",
}

_LEGACY_REDIRECT_PREFIXES = (
    ("angelo_sculpt_", "Interactive sculpt tools require Angelo's window; use angelo_server_session_tool(tool='angelo_scene_program', ...) with sculpt_layer_ops, char_proportion_sculpt, or subd_cage_ops (angelo_server_catalog(query='sculpt', scope='ACTION'))."),
    ("angelo_rig_hand_", "Interactive hand-rigging tools require Angelo's window; use angelo_server_session_tool(tool='angelo_scene_program', ...) with hand_grab_prop, bone_set, ik_setup, or rig_anim_studio_ops."),
    ("angelo_library_", "Angelo Library browsing requires Angelo's window; upload via angelo_server_upload and call angelo_server_session_tool(tool='angelo_import_file', arguments={upload_id:...})."),
    ("angelo_part_", "Parallel desktop part workers require Angelo's window; use angelo_server_session_tool(tool='angelo_scene_program', arguments={zones:[...]}) or multiple angelo_server_session_create sessions."),
    ("angelo_engine_link", "Live desktop engine link requires Angelo's window; use angelo_server_session_tool(tool='angelo_scene_program', ...) with engine_asset_link or vat_livelink_ops."),
)


def build_call_tool_entry(*, headless=False):
    """Return the compact MCP tool entry for ``angelo_call_tool``."""
    desc = (
        "Call headless/extra tool from catalog_search(scope='TOOL')."
        if headless else
        "Call any allowed unlisted Angelo tool from catalog_search(scope='TOOL')."
    )
    return {
        "name": CALL_TOOL_NAME,
        "description": desc,
        "inputSchema": copy.deepcopy(CALL_TOOL_SCHEMA),
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True},
    }


def _reject_json_constant(token):
    raise ValueError(f"Non-finite JSON constant in angelo_call_tool arguments: {token}")


def validate_call_tool_args(arguments):
    """Validate ``angelo_call_tool`` arguments -> ``(target_tool, target_args)`` or raise ValueError."""
    if not isinstance(arguments, dict):
        raise ValueError("angelo_call_tool arguments must be a JSON object")
    extra = sorted(set(arguments) - {"tool", "arguments"})
    if extra:
        shown = ", ".join(str(k)[:48] for k in extra[:6])
        more = f" (+{len(extra) - 6} more)" if len(extra) > 6 else ""
        raise ValueError(f"Unexpected arguments for angelo_call_tool: {shown}{more}")
    raw_tool = arguments.get("tool")
    if not isinstance(raw_tool, str) or not _VALID_TOOL_RE.fullmatch(raw_tool.strip()):
        raise ValueError("angelo_call_tool requires a valid 'tool' name matching [A-Za-z][A-Za-z0-9_]{0,95}")
    target = raw_tool.strip()
    if target == CALL_TOOL_NAME:
        raise ValueError("angelo_call_tool cannot invoke itself recursively")
    raw_args = arguments.get("arguments")
    if raw_args is None:
        return target, {}
    if isinstance(raw_args, str) and raw_args.strip().startswith("{"):
        try:
            parsed = json.loads(raw_args, parse_constant=_reject_json_constant)
        except ValueError as err:
            raise ValueError(f"angelo_call_tool 'arguments' JSON string could not be parsed: {err}") from None
        if isinstance(parsed, dict):
            return target, parsed
    if not isinstance(raw_args, dict):
        raise ValueError("angelo_call_tool 'arguments' must be a JSON object when provided")
    return target, dict(raw_args)


def headless_unavailable_hint(tool_name, *, server_unified=False, server_legacy=False):
    """Return a concise, mode-accurate redirect hint for a tool unavailable in headless/server mode."""
    name = str(tool_name or "").strip()
    if server_legacy:
        if name in _LEGACY_REDIRECT_EXACT:
            return _LEGACY_REDIRECT_EXACT[name]
        for prefix, hint in _LEGACY_REDIRECT_PREFIXES:
            if name.startswith(prefix):
                return hint
        return "Desktop GUI tools are unavailable on angelo-server; use angelo_server_session_tool(tool='angelo_scene_program'|'angelo_query'|'angelo_measure'|'angelo_view', ...) or angelo_server_catalog."
    if name == "angelo_execute_python":
        from . import perf_flags
        dsl = "angelo_scene_program(script=...) APVM-Lite DSL or " if perf_flags.p1_apvm() else ""
        return f"Unreviewed Python requires Angelo's desktop window; use {dsl}angelo_scene_program(operations=[...]) (319 native actions + operator_run)."
    if name in _HEADLESS_REDIRECT_EXACT:
        msg = _HEADLESS_REDIRECT_EXACT[name]
        if server_unified and name == "angelo_job_cancel":
            return "Use angelo_call_tool(tool='angelo_server_job_cancel', arguments={job_id:...}) for async angelo-server jobs."
        return msg
    for prefix, hint in _HEADLESS_REDIRECT_PREFIXES:
        if name.startswith(prefix):
            return hint
    return (
        "Desktop GUI/agent controls are unavailable in headless mode; drive 3D directly via "
        "angelo_query, angelo_measure, angelo_view, angelo_scene_program, and angelo_call_tool."
    )


@functools.lru_cache(maxsize=1)
def headless_background_direct_tools():
    """Direct Angelo tools that execute inside a zero-UI ``--background`` worker (excludes Python/GUI)."""
    from . import external_background, external_clients
    reads, edits = external_background.background_tools()
    return frozenset(((reads | edits) & external_clients.DIRECT_TOOLS) | {"angelo_job_start"})


@functools.lru_cache(maxsize=1)
def headless_background_mutating_tools():
    """Mutating background-runnable direct tools (for dirty tracking in unified server sessions)."""
    from . import external_background, external_clients
    _reads, edits = external_background.background_tools()
    return frozenset((edits & external_clients.DIRECT_TOOLS) | SERVER_SESSION_EXTRA_NAMES)


@functools.lru_cache(maxsize=1)
def headless_callable_tools():
    """All tools callable in local ``--mode headless`` (canonical 12 + background-runnable direct tools)."""
    from . import headless_mcp_contract
    return headless_mcp_contract.HEADLESS_TOOL_SET | headless_background_direct_tools()


@functools.lru_cache(maxsize=1)
def _server_mcp_tools():
    """Load ``angelo_server_mcp.TOOLS`` safely (cached; case-insensitive sys.path check for Windows)."""
    try:
        scripts_angelo = Path(__file__).resolve().parents[2] / "angelo"
        if scripts_angelo.is_dir():
            norm_dir = os.path.normcase(str(scripts_angelo))
            if not any(os.path.normcase(p) == norm_dir for p in sys.path):
                sys.path.insert(0, str(scripts_angelo))
        import angelo_server_mcp
        return tuple(getattr(angelo_server_mcp, "TOOLS", ()))
    except Exception:  # noqa: BLE001
        return ()


def _headless_canonical_specs():
    """Return the exact 12 headless tool schemas so scope='TOOL' never advertises desktop-only args."""
    from . import headless_mcp_contract
    return tuple(headless_mcp_contract.build_headless_manifest_standalone()["tools"])


@functools.lru_cache(maxsize=8)
def mode_tool_catalog_context(mode, *, server_unified=False, server_legacy=False):
    """Build cached mode-aware filtering & invocation metadata for ``angelo_action_catalog_search(scope='TOOL')``."""
    from . import external_mcp_tools, headless_mcp_contract

    if server_legacy:
        srv_tools = _server_mcp_tools()
        srv_names = frozenset(t["name"] for t in srv_tools if isinstance(t, dict) and t.get("name"))
        session_tools = headless_background_direct_tools() | SERVER_SESSION_EXTRA_NAMES
        extra = srv_tools + SERVER_SESSION_EXTRA_SPECS
        return {
            "mode": "server-legacy",
            "allowed_tools": srv_names | session_tools,
            "extra_tools": extra,
            "direct_listed": srv_names,
            "call_via_tool": "angelo_server_session_tool",
            "unavailable_candidates": frozenset(external_mcp_tools.ALL_NAMES - session_tools - srv_names),
            "unavailable_hint_fn": lambda n: headless_unavailable_hint(n, server_legacy=True),
        }

    resolved = str(mode or "compact").strip().lower()
    if resolved == "headless" or server_unified:
        base_callable = headless_callable_tools()
        extra = list(_headless_canonical_specs())
        allowed = set(base_callable)
        if server_unified:
            srv_tools = [t for t in _server_mcp_tools() if isinstance(t, dict) and t.get("name") in UNIFIED_SERVER_EXTRA_TOOLS]
            extra.extend(srv_tools)
            extra.extend(SERVER_SESSION_EXTRA_SPECS)
            allowed |= {t["name"] for t in srv_tools} | SERVER_SESSION_EXTRA_NAMES
        direct_listed = headless_mcp_contract.HEADLESS_TOOL_SET
        unavail_pool = frozenset(external_mcp_tools.ALL_NAMES - allowed)
        return {
            "mode": "server-unified" if server_unified else "headless",
            "allowed_tools": frozenset(allowed),
            "extra_tools": tuple(extra),
            "direct_listed": direct_listed,
            "call_via_tool": CALL_TOOL_NAME,
            "unavailable_candidates": unavail_pool,
            "unavailable_hint_fn": lambda n: headless_unavailable_hint(n, server_unified=server_unified),
        }

    # Desktop External MCP modes: compact, deferred, full (all share ALL_NAMES; never expose NEVER_FOR_APPS).
    # Include DIRECT_MCP_TOOLS so worker-compatible tools keep their `part` parameter in scope='TOOL' schemas.
    extra = list(external_mcp_tools.DIRECT_MCP_TOOLS) + list(external_mcp_tools.AGENT_TOOLS) + list(external_mcp_tools.PART_TOOLS)
    allowed = set(external_mcp_tools.ALL_NAMES)
    if resolved == "compact":
        extra.append(build_call_tool_entry(headless=False))
        allowed.add(CALL_TOOL_NAME)
        direct_listed = external_mcp_tools.COMPACT_MCP_NAMES
        call_via = CALL_TOOL_NAME
    elif resolved == "deferred":
        extra.append(build_call_tool_entry(headless=False))
        allowed.add(CALL_TOOL_NAME)
        direct_listed = external_mcp_tools.DEFERRED_MCP_NAMES
        call_via = CALL_TOOL_NAME
    else:
        direct_listed = external_mcp_tools.ALL_NAMES
        call_via = None
    return {
        "mode": resolved,
        "allowed_tools": frozenset(allowed),
        "extra_tools": tuple(extra),
        "direct_listed": direct_listed,
        "call_via_tool": call_via,
        "unavailable_candidates": frozenset(),
        "unavailable_hint_fn": None,
    }


def auto_open_discovery_summary():
    """Compact studio & tool discovery reminder attached when zero-lifecycle auto-opens a blank headless session."""
    from . import studio_profiles
    return {
        "available_studios": list(studio_profiles.PROFILE_ORDER),
        "hint": (
            "Call angelo_action_catalog_search(studios=[...]|family_index=true|scope='TOOL'|scope='FEATURE') "
            "for studio signatures/extra tools, and invoke unlisted tools via angelo_call_tool."
        ),
    }


def _score_tool_pool(pool, q_raw, tokens, cat_low):
    from . import view_diag_math
    diag_kw = view_diag_math.TOOL_DIAG_KEYWORDS
    scored = []
    for name, tool in pool.items():
        desc = str(tool.get("description") or "")
        schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        name_low, desc_low, props_low = name.lower(), desc.lower(), tuple(p.lower() for p in props)
        kw_blob = " ".join(diag_kw.get(name, ()))
        if cat_low and cat_low not in " ".join((name_low, desc_low, " ".join(props_low), kw_blob)):
            continue
        if not tokens:
            score = 1.0
        else:
            score = 10000.0 if q_raw == name_low else (400.0 if q_raw and name_low.startswith(q_raw) else 0.0)
            if kw_blob and q_raw and any(q_raw == kw or kw in q_raw for kw in diag_kw.get(name, ())):
                score += 60.0
            for tok in tokens:
                if tok in name_low.split("_"):
                    score += 25.0
                elif tok in name_low:
                    score += 10.0
                if tok in desc_low:
                    score += 3.0
                if any(tok in p for p in props_low):
                    score += 2.0
                if kw_blob and tok in kw_blob:
                    score += 15.0
        if score > 0.0:
            scored.append((score, name, tool, desc, schema))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return scored


def search_mode_tool_catalog(query="", category=None, limit=6, *, compact=None, include_schema=False, tool_context=None):
    """Mode-aware ``scope='TOOL'`` catalog search filtering to actually callable tools with ``call_via`` annotations."""
    from . import agent_catalog_examples

    ctx = tool_context or {}
    allowed = ctx.get("allowed_tools")
    extra_tools = ctx.get("extra_tools") or ()
    direct_listed = ctx.get("direct_listed")
    call_via = ctx.get("call_via_tool")

    # Build cached pool without hashing mutable dicts (cache by mode + length + names).
    cache_id = (ctx.get("mode") or "", allowed, tuple(t["name"] for t in extra_tools if isinstance(t, dict) and t.get("name")))
    pool, full_pool = _get_or_build_pools(cache_id, allowed, extra_tools)

    q_raw = str(query or "").strip().lower()
    tokens = [t for t in re.split(r"[^a-z0-9\u3040-\u9fff]+", q_raw) if t]
    cat_low = str(category or "").strip().lower()
    scored = _score_tool_pool(pool, q_raw, tokens, cat_low)

    use_compact = bool(compact) and not include_schema
    matches = []
    for _sc, name, tool, desc, schema in scored[:max(1, min(25, int(limit)))]:
        ann = tool.get("annotations") or {}
        if use_compact:
            props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            entry = {
                "name": name, "kind": name, "description": desc[:120],
                "read_only": bool(ann.get("readOnlyHint", False)),
                "required": list(schema.get("required") or ()),
                "param_names": list(props.keys())[:10],
            }
        else:
            params_out, _raw = agent_catalog_examples._compact_param_summary(schema)
            entry = {
                "name": name, "kind": name, "description": desc[:220],
                "read_only": bool(ann.get("readOnlyHint", False)),
                "required": list(schema.get("required") or ()), "parameters": params_out,
            }
        if call_via and direct_listed is not None and name not in direct_listed:
            entry["call_via"] = call_via
        if include_schema:
            entry["inputSchema"] = copy.deepcopy(schema)
        matches.append(entry)

    out = {"ok": True, "scope": "TOOL", "total_tools": len(pool), "query": str(query or ""), "matches": matches}
    if use_compact:
        out["compact"] = True
    if ctx.get("mode"):
        out["mode"] = ctx["mode"]
    if call_via:
        out["call_via"] = call_via

    unavail_names = ctx.get("unavailable_candidates")
    hint_fn = ctx.get("unavailable_hint_fn")
    if unavail_names and callable(hint_fn) and tokens:
        unavail_pool = {n: full_pool[n] for n in unavail_names if n in full_pool}
        u_scored = _score_tool_pool(unavail_pool, q_raw, tokens, cat_low)
        if u_scored:
            out["unavailable_in_mode"] = [
                {"tool": name, "use_instead": hint_fn(name)} for _sc, name, _t, _d, _s in u_scored[:3]
            ]
    return out


_POOL_CACHE = {}


def _get_or_build_pools(cache_id, allowed, extra_tools):
    cached = _POOL_CACHE.get(cache_id)
    if cached is not None:
        return cached
    from . import external_mcp_tools, tool_specs
    full_pool = dict(tool_specs.TOOL_MAP)
    for t in list(external_mcp_tools.AGENT_TOOLS) + list(external_mcp_tools.PART_TOOLS):
        if isinstance(t, dict) and t.get("name"):
            full_pool.setdefault(t["name"], t)
    for t in extra_tools:
        if isinstance(t, dict) and t.get("name"):
            full_pool[t["name"]] = t
    pool = {n: t for n, t in full_pool.items() if n in allowed} if allowed is not None else dict(tool_specs.TOOL_MAP)
    if len(_POOL_CACHE) >= 16:
        _POOL_CACHE.clear()
    _POOL_CACHE[cache_id] = (pool, full_pool)
    return pool, full_pool


def dispatch_call_tool(server, identity, arguments, params=None):
    """Validate and dispatch ``angelo_call_tool`` through ``server.call``, preserving ``_meta``."""
    try:
        target_tool, target_args = validate_call_tool_args(arguments)
    except ValueError as err:
        return {"content": [{"type": "text", "text": str(err)}],
                "structuredContent": {"code": "invalid", "message": str(err)}, "isError": True}
    if target_tool == "angelo_execute_python":
        if getattr(server, "_active_mode", lambda: "compact")() == "headless":
            return headless_refusal_response(target_tool, "session")
        msg = "Call angelo_execute_python directly; angelo_call_tool does not proxy raw Python execution."
        return {"content": [{"type": "text", "text": msg}],
                "structuredContent": {"code": "refused", "message": msg}, "isError": True}
    inner_params = {"name": target_tool, "arguments": target_args}
    if isinstance(params, dict) and isinstance(params.get("_meta"), dict):
        inner_params["_meta"] = dict(params["_meta"])
    return server.call(identity, inner_params)


def headless_refusal_response(name, scope):
    """Build a structured ``not_available`` MCP error with a headless redirect hint."""
    hint = headless_unavailable_hint(name)
    payload = {"code": "not_available", "message": f"{name} is unavailable in --mode headless. {hint}",
               "use_instead": hint, "acts_on": scope}
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}],
            "structuredContent": payload, "isError": True}
