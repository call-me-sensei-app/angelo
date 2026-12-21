# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a connected MCP app is offered: direct Angelo tools, parallel part workers, and agent tools.

Since 2.4.0 a connected MCP app can call Angelo's typed 3D tools directly (zero inner LLM loop,
same approvals, Undo, snapshots, confinement and verified read-backs as Angelo's own agent),
run isolated parallel part workers (``angelo_part_*``) so external subagents can edit separate
parts concurrently and merge them in one Undo step, open ``.blend`` files in ``background`` or
``hidden`` mode, OR delegate open-ended tasks to Angelo's built-in 3D agent (``angelo_send``,
``angelo_status``, ``angelo_read``); doc/angelo/external_mcp.rst.

``TOOLSET_VERSION`` is unchanged. The instructions start with ``Angelo (Hyperbond Studio) is a 3D app``
and name the Blender release (``prompt_registry.json``).
"""

import copy
import json
import os

from .blender_release import RELEASE
from .claude_direct_schema import tool_list as direct_tool_list
from .external_clients import DIRECT_TOOLS
from .external_mcp_visibility import VISIBILITY_TOOLS
from .tool_specs import TOOL_MAP
from . import worker_refusals
from .worker_script import SCRIPT

MAX_AGENT_WAIT = 50   # external_service.MAX_AGENT_WAIT: one read never outlasts an MCP client's tool timeout.
MCP_MODES = frozenset({"full", "deferred"})
CATALOG_TOOL_NAME = "angelo_action_catalog_search"

INSTRUCTIONS = """Angelo (Hyperbond Studio) is a 3D app built on Blender %s with both direct typed 3D tools and its own AI \
agent. This is Angelo's own MCP server.
Direct tools: call Angelo's typed tools directly (scene queries, views, mesh/sculpt/UV/material/rig/animation edits, \
engine checks/exports, angelo_attachment_file for attached context folders, and angelo_execute_python) with zero inner \
LLM loop. Short o<n> handles and inferred bindings work across calls; discover 200+ scene-program actions with \
action_catalog_search or angelo_agent_capabilities; call angelo_blender_api before writing angelo_execute_python.
Parallel parts: open isolated background workers with angelo_part_open, pass part="<id>" to worker-compatible direct \
tools, inspect with angelo_part_list, merge in one Undo step with angelo_part_merge, and close with angelo_part_close.
Background files: angelo_open_file mode="background" runs direct tools on a .blend without GUI; mode="hidden" opens a \
hidden Angelo window for full agent/export work.
Specialist agent: angelo_send, angelo_status, angelo_read, angelo_stop, angelo_settings, angelo_new_chat, \
angelo_scene, angelo_viewport, angelo_look, angelo_window, angelo_state, angelo_usage and angelo_image delegate to \
Angelo's built-in 3D agent.
Approvals, loosening the approval setting, script consent and Undo always belong to the person in Angelo: bounded typed \
edits run automatically in Auto mode while angelo_execute_python and Ask mode wait for human approval. Verified checks \
prove what changed.""" % RELEASE

DEFERRED_INSTRUCTIONS = """Angelo (Hyperbond Studio) is a 3D app built on Blender %s (deferred compact MCP mode).
Discovery: call angelo_action_catalog_search first to search all 200+ scene-program actions (returns compact schemas, \
routing hints, and copy-pasteable valid examples with zero approval/Undo). Call angelo_agent_capabilities for exact \
schemas of any deferred Angelo tool (all 81 direct/agent/part tools remain callable once discovered); call \
angelo_blender_api before angelo_execute_python.
Core workflow: inspect with angelo_inspect_scene / angelo_scene_object / angelo_scene_settings / angelo_view, edit \
with angelo_scene_program (short o<n> handles and inferred bindings work across calls), or run parallel workers via \
angelo_part_open / angelo_part_list / angelo_part_merge / angelo_part_close and background files via angelo_open_file \
/ angelo_file_status / angelo_close_file / angelo_show / angelo_answer_approval. Delegate autonomous work via \
angelo_send / angelo_read / angelo_status / angelo_stop.
Approvals, loosening the approval setting, script consent and Undo always belong to the person in Angelo.""" % RELEASE

_WAIT = {"type": "number", "minimum": 0, "maximum": MAX_AGENT_WAIT,
         "description": "Seconds to wait for updates (default 0)."}
_CONVERSATION = {"type": "string", "description": "Earlier conversation id (default: current)."}

CATALOG_SEARCH_TOOL = {
    "name": CATALOG_TOOL_NAME,
    "title": "Search Angelo's 200+ scene-program actions",
    "description": ("Instant read-only search across all Angelo scene-program actions. Returns compact parameter "
                    "schemas, routing hints (see_also/instead_of), and validated minimal_example payloads. "
                    "No Blender mutation, approval card, or Undo step."),
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "maxLength": 128,
                      "description": "Action kind or keyword query (e.g. 'mesh_smart_extrude', 'openpbr', 'export')."},
            "category": {"type": "string", "maxLength": 32,
                         "description": "Optional domain/category filter."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 6,
                      "description": "Maximum matches to return (1-25, default 6)."},
            "compact": {"type": "boolean",
                        "description": "Compact summaries for multi-match discovery (default true when limit > 1)."},
            "include_schema": {"type": "boolean", "default": False,
                               "description": "Include full parameter schemas and minimal_example on every match."},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}

AGENT_TOOLS = [
    {"name": "angelo_send", "title": "Message Angelo's agent",
     "description": ("Send plain-language instructions to Angelo's built-in 3D agent (starts a turn when idle, "
                     "steers or queues while running). Returns delivered, task id for angelo_status, state, and "
                     "cursor for angelo_read."),
     "inputSchema": {"type": "object", "properties": {
         "message": {"type": "string", "minLength": 1, "maxLength": 32000,
                     "description": "Plain-language request for Angelo's agent."},
         "wait_seconds": _WAIT,
         "goal": {"type": "string", "minLength": 1, "maxLength": 2000,
                  "description": "Completion criterion for multi-round goal mode."},
         "model": {"type": "string", "description": "Model id from angelo_settings."},
         "connection": {"type": "string", "description": "connection_id when multiple connections offer model."},
         "effort": {"type": "string", "description": "Reasoning effort offered by model; empty for default."},
         "attachments": {"type": "array", "maxItems": 4,
                         "description": "Images ({data: base64, mime}) or project files ({path}).",
                         "items": {"type": "object", "properties": {
                             "data": {"type": "string"},
                             "mime": {"type": "string", "enum": ["image/png", "image/jpeg", "image/webp"]},
                             "path": {"type": "string"}}, "additionalProperties": False}}},
         "required": ["message"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}},
    {"name": "angelo_read", "title": "Read Angelo's agent",
     "description": ("Read External conversation rows since cursor (replies, tool statuses, picture ids, notices) "
                     "and state (turn, pending approval, queued messages). Pass returned cursor next time."),
     "inputSchema": {"type": "object", "properties": {
         "cursor": {"type": "string", "description": "Cursor from prior angelo_send or angelo_read."},
         "wait_seconds": _WAIT,
         "detail": {"type": "string", "enum": ["brief", "full"],
                    "description": "full includes tool arguments and longer results (default brief)."},
         "conversation": _CONVERSATION},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_status", "title": "Status of a task for Angelo's agent",
     "description": ("Poll an angelo_send task: turn state, step, elapsed seconds, token/USD usage, rows since "
                     "cursor, and terminal result (or expired/not_sent). Stop polling once result or expired arrives."),
     "inputSchema": {"type": "object", "properties": {
         "task": {"type": "string", "description": "Task id from angelo_send (default: latest)."},
         "cursor": {"type": "string", "description": "Cursor from last call."},
         "wait_seconds": _WAIT, "conversation": _CONVERSATION},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_image", "title": "A picture Angelo's agent got",
     "description": "Fetch one conversation picture (view or render) by its id.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "Picture id from a row's images."},
         "conversation": _CONVERSATION},
         "required": ["id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_scene", "title": "The scene as Angelo's agent sees it",
     "description": "Read active, selected, and recently changed objects with sizes, modifiers, revisions, mode, and frame.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_viewport", "title": "The viewport as Angelo's agent sees it",
     "description": "Capture the scene from the current viewport direction.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_stop", "title": "Stop Angelo's agent",
     "description": "Stop the active turn in this conversation; committed edits remain and queued messages are cancelled.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]
AGENT_TOOLS += [
    {"name": "angelo_settings", "title": "Angelo agent settings",
     "description": ("Read or update model, effort, and approval (ASK or READ_ONLY; AUTO_BOUNDED/consent require "
                     "human action in Angelo). Call with no arguments to read only."),
     "inputSchema": {"type": "object", "properties": {
         "model": {"type": "string", "description": "Model id from connected models."},
         "connection": {"type": "string", "description": "connection_id when multiple connections offer model."},
         "effort": {"type": "string", "description": "Offered effort; empty for default."},
         "approval": {"type": "string", "enum": ["ASK", "READ_ONLY", "AUTO_BOUNDED"]}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_new_chat", "title": "New conversation with Angelo's agent",
     "description": "Start a fresh External conversation (prior chats remain readable via angelo_read).",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]
from .external_mcp_hidden_tools import HIDDEN_TOOLS  # noqa: E402  Angelo without its window.
AGENT_TOOLS += HIDDEN_TOOLS
AGENT_TOOLS += VISIBILITY_TOOLS   # Views, the window, its state and usage (external_mcp_visibility).
AGENT_NAMES = frozenset(tool["name"] for tool in AGENT_TOOLS)

# Parallel external-subagent parts (2.4.0, external_parts): isolated --background worker Blenders with zero inner LLM.
PART_TOOLS = [
    {"name": "angelo_part_open", "title": "Open parallel part worker",
     "description": ("Start an isolated --background Blender worker for a named part so subagents can build/edit "
                     "concurrently. Returns a part id to pass as part=\"<id>\" on direct tools."),
     "inputSchema": {"type": "object", "properties": {
         "name": {"type": "string", "minLength": 1, "maxLength": 64,
                  "description": "Short part name (e.g. 'pillar', 'lantern')."},
         "source_file": {"type": "string", "maxLength": 4096,
                         "description": "Optional starting .blend path (blank if omitted)."}},
         "required": ["name"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_part_list", "title": "List parallel parts",
     "description": "List open parallel part workers with state, object counts, bounds, and merge status.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_part_merge", "title": "Merge parallel parts into main scene",
     "description": "Append objects from idle parallel parts into the main scene in one Undo step with optional placements.",
     "inputSchema": {"type": "object", "properties": {
         "parts": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "properties": {
                 "part": {"type": "string", "minLength": 1, "maxLength": 32,
                          "description": "Part id from angelo_part_open."},
                 "again": {"type": "boolean", "description": "Allow re-merging an already merged part."},
                 "placements": {"type": "array", "maxItems": 32, "items": {
                     "type": "object", "properties": {
                         "location": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                         "rotation_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                         "scale": {"oneOf": [{"type": "number"},
                                             {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}]},
                         "ground": {"type": "number"}},
                     "additionalProperties": False}}},
             "required": ["part"], "additionalProperties": False}}},
         "required": ["parts"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_part_close", "title": "Close parallel part worker",
     "description": "Stop and remove an open parallel part worker and its temporary file.",
     "inputSchema": {"type": "object", "properties": {
         "part": {"type": "string", "minLength": 1, "maxLength": 32,
                  "description": "Part id from angelo_part_open (or 'all')."}},
         "required": ["part"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False}},
]
PART_NAMES = frozenset(tool["name"] for tool in PART_TOOLS)

_PART_PARAM = {"type": "string", "minLength": 1, "maxLength": 32,
               "description": "Parallel part id from angelo_part_open."}


def _short_description(text, limit=160):
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    sentence = clean.split(". ", 1)[0]
    if 20 <= len(sentence) <= limit:
        return sentence + "."
    return clean[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _strip_nested_prose(node, *, root=True):
    """Strip redundant nested schema description/title prose while keeping every structural constraint intact."""
    if isinstance(node, dict):
        return {
            k: _strip_nested_prose(v, root=False)
            for k, v in node.items()
            if not (not root and k in ("description", "title"))
        }
    if isinstance(node, list):
        return [_strip_nested_prose(item, root=False) for item in node]
    return node


def _build_direct_mcp_tools():
    reads, edits = worker_refusals.worker_tools()
    part_compatible = (reads | edits) - {SCRIPT}
    built = []
    for item in direct_tool_list(DIRECT_TOOLS):
        name = item["name"]
        spec = TOOL_MAP.get(name, {})
        schema = _strip_nested_prose(copy.deepcopy(item["inputSchema"]), root=True)
        entry = {"name": name, "inputSchema": schema}
        entry["description"] = _short_description(item.get("description") or spec.get("description", ""))
        if isinstance(spec.get("annotations"), dict):
            entry["annotations"] = dict(spec["annotations"])
        if name in part_compatible:
            if isinstance(schema, dict) and schema.get("type") == "object":
                props = schema.setdefault("properties", {})
                if "part" not in props:
                    props["part"] = dict(_PART_PARAM)
        built.append(entry)
    return built


DIRECT_MCP_TOOLS = _build_direct_mcp_tools()
DIRECT_NAMES = frozenset(tool["name"] for tool in DIRECT_MCP_TOOLS)
ALL_TOOLS = AGENT_TOOLS + PART_TOOLS + DIRECT_MCP_TOOLS
ALL_NAMES = AGENT_NAMES | PART_NAMES | DIRECT_NAMES
_CATALOG = json.dumps({"tools": ALL_TOOLS, "instructions": INSTRUCTIONS}, ensure_ascii=False, separators=(",", ":"))

_DEFERRED_CORE_DIRECT_NAMES = (
    "angelo_agent_capabilities",
    "angelo_inspect_scene",
    "angelo_scene_object",
    "angelo_scene_settings",
    "angelo_view",
    "angelo_scene_program",
    "angelo_execute_python",
    "angelo_blender_api",
)
_DEFERRED_AGENT_NAMES = (
    "angelo_send",
    "angelo_read",
    "angelo_status",
    "angelo_stop",
    "angelo_open_file",
    "angelo_file_status",
    "angelo_export_file",
    "angelo_close_file",
    "angelo_show",
    "angelo_answer_approval",
)

_COMPACT_PROGRAM_SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"type": "string", "enum": ["APPLY", "PREVIEW"]},
        "read_set": {"type": "array", "items": {"type": "object"}},
        "write_set": {"type": "array", "items": {"type": "object"}},
        "operations": {
            "type": "array",
            "minItems": 1,
            "maxItems": 32,
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string"},
                    "target": {},
                    "parameters": {"type": "object"},
                },
                "required": ["kind"],
            },
        },
        "expected_checks": {"type": "array", "items": {"type": "object"}},
        "post_views": {"type": "array", "items": {"type": "object"}},
        "post": {"type": "object"},
        "rollback": {"type": "boolean"},
        "part": dict(_PART_PARAM),
    },
    "required": ["mode", "operations"],
    "additionalProperties": False,
}


def _build_deferred_mcp_tools():
    by_name = {tool["name"]: tool for tool in ALL_TOOLS}
    compact = [copy.deepcopy(CATALOG_SEARCH_TOOL)]
    for name in _DEFERRED_CORE_DIRECT_NAMES:
        tool = by_name.get(name)
        if tool is None:
            continue
        entry = copy.deepcopy(tool)
        if name == "angelo_scene_program":
            entry["description"] = (
                "Run 1-32 native Blender actions (APPLY or PREVIEW). Call angelo_action_catalog_search "
                "first for exact action kinds, schemas, and minimal_example payloads."
            )
            entry["inputSchema"] = copy.deepcopy(_COMPACT_PROGRAM_SCHEMA)
        compact.append(entry)
    for name in _DEFERRED_AGENT_NAMES:
        if name in by_name:
            compact.append(copy.deepcopy(by_name[name]))
    for tool in PART_TOOLS:
        compact.append(copy.deepcopy(tool))
    return compact


DEFERRED_MCP_TOOLS = _build_deferred_mcp_tools()
DEFERRED_MCP_NAMES = frozenset(tool["name"] for tool in DEFERRED_MCP_TOOLS)
_DEFERRED_CATALOG = json.dumps(
    {"tools": DEFERRED_MCP_TOOLS, "instructions": DEFERRED_INSTRUCTIONS},
    ensure_ascii=False,
    separators=(",", ":"),
)


def mcp_mode(environ=None):
    """Return active MCP discovery mode: 'deferred' when ANGELO_MCP_MODE=deferred|compact, else 'full'."""
    env = os.environ if environ is None else environ
    raw = str(env.get("ANGELO_MCP_MODE", "") or "").strip().lower()
    if raw in {"deferred", "compact"}:
        return "deferred"
    return "full"


def app_tools(mode=None):
    """The ``tools`` answer for a connected app: its MCP tool list and server instructions.

    Defaults to full mode (all 81 tools) unless ``mode='deferred'`` or ``ANGELO_MCP_MODE=deferred``.
    """
    resolved = str(mode or mcp_mode()).strip().lower()
    if resolved in {"deferred", "compact"}:
        return json.loads(_DEFERRED_CATALOG)
    return json.loads(_CATALOG)
