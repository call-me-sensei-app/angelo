# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MCP tool entries for Angelo without its window (``external_mcp_hidden``), part of the agent tools
(``external_mcp_tools.AGENT_TOOLS``). doc/angelo/mcp_headless_window.rst."""

HIDDEN_TOOLS = [
    {"name": "angelo_open_file", "title": "Work on a .blend without Angelo's window",
     "description": ("Open a .blend without GUI: mode='background' starts a direct-tool worker; "
                     "mode='hidden' (macOS/Windows) starts hidden-window Angelo."),
     "inputSchema": {"type": "object", "properties": {
         "file": {"type": "string", "description": "Absolute .blend path."},
         "mode": {"type": "string", "enum": ["background", "hidden", "auto"],
                  "description": "background (default headless/Linux), auto, or hidden."},
         "output": {"type": "string", "description": "Output .blend path."},
         "in_place": {"type": "boolean", "description": "Save back to file (default false)."},
         "preview": {"type": "boolean", "description": "Start local Three.js preview URL."},
         "include_signatures": {"type": "boolean", "description": "Return core signature card (default true)."},
         "studios": {"type": "array", "items": {"type": "string"}, "description": "Studio packs."},
         "profile": {"type": "string", "description": "Single studio pack."},
         "caps": {"type": "object", "description": "mode='hidden' limits.",
                  "properties": {"minutes": {"type": "number"}, "usd": {"type": "number"},
                                 "tokens": {"type": "integer"}}, "additionalProperties": False}},
         "required": ["file"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_file_status", "title": "The file Angelo works on without its window",
     "description": "Report the .blend currently open without Angelo's window, if any.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_close_file", "title": "End the session without Angelo's window",
     "description": "End the angelo_open_file session, save next to the source file, and quit.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_import_file", "title": "Import a 3D/CAD asset into a background file",
     "description": "Import a 3D/CAD asset into the open mode='background' scene.",
     "inputSchema": {"type": "object", "properties": {
         "file": {"type": "string", "description": "Asset path."},
         "format": {"type": "string", "enum": ["FBX", "GLB", "GLTF", "USD", "USDC", "USDA", "USDZ", "OBJ", "ABC", "STL", "PLY", "STEP", "IGES", "DXF", "3DM", "VRM", "VRMA"]},
         "scale": {"type": "number"},
         "max_objects": {"type": "integer"},
         "max_vertices": {"type": "integer"}},
         "required": ["file"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_export_file", "title": "Export from a headless background file",
     "description": "Export the open mode='background' scene to a 3D/CAD format or game engine target (+readback).",
     "inputSchema": {"type": "object", "properties": {
         "target": {"type": "string", "enum": ["ROBLOX", "GODOT", "UNITY", "UNREAL"]},
         "format": {"type": "string", "enum": ["AUTO", "GLB", "GLTF", "FBX", "USD", "USDC", "USDA", "USDZ", "OBJ", "ABC", "STL", "PLY", "3MF", "DAE", "DXF", "X3D", "PMX", "STEP", "IGES", "3DM", "BLEND", "VRM", "VRM0", "VRMA"]},
         "output": {"type": "string", "description": "Relative output filename."},
         "selection_only": {"type": "boolean"},
         "overwrite": {"type": "boolean"}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False}},
    {"name": "angelo_answer_approval", "title": "Decline a waiting approval",
     "description": ("Decline the waiting state.approval card from angelo_read after angelo_open_file. "
                     "You can only decline: approve answers needs_person (use angelo_show for human approval)."),
     "inputSchema": {"type": "object", "properties": {
         "card": {"type": "string", "description": "state.approval.card from angelo_read."},
         "answer": {"type": "string", "enum": ["decline", "approve"]}},
         "required": ["card", "answer"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_show", "title": "Show Angelo's window",
     "description": ("Bring hidden-window Angelo to the foreground so the person can answer state.approval or take over. "
                     "Tell your human first."),
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]
