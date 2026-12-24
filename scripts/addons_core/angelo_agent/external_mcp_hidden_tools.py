# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MCP tool entries for Angelo without its window (``external_mcp_hidden``), part of the agent tools
(``external_mcp_tools.AGENT_TOOLS``). doc/angelo/mcp_headless_window.rst."""

HIDDEN_TOOLS = [
    {"name": "angelo_open_file", "title": "Work on a .blend without Angelo's window",
     "description": ("Open a .blend without Angelo's GUI. mode='background' starts an isolated --background worker "
                     "for direct tools (saves to a working copy unless output or in_place is set). mode='hidden' "
                     "(default, macOS/Windows) starts hidden-window Angelo for agent/export work on a working copy."),
     "inputSchema": {"type": "object", "properties": {
         "file": {"type": "string", "description": "Absolute .blend path."},
         "mode": {"type": "string", "enum": ["hidden", "background"],
                  "description": "hidden (default) or background worker."},
         "output": {"type": "string", "description": "mode='background' output .blend path."},
         "in_place": {"type": "boolean", "description": "mode='background': save back to file (default false)."},
         "preview": {"type": "boolean",
                     "description": "mode='background': start local Three.js live preview URL (127.0.0.1)."},
         "caps": {"type": "object", "description": "mode='hidden': lower session limits (minutes, usd, tokens).",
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
     "description": ("Import FBX, GLB, glTF, USD/USDC/USDA/USDZ, OBJ, ABC, STL, PLY, STEP, IGES, DXF, or 3DM "
                     "into the open mode='background' scene with symlink, URI, and texture-folder confinement."),
     "inputSchema": {"type": "object", "properties": {
         "file": {"type": "string", "description": "Asset path (absolute or beside working .blend)."},
         "format": {"type": "string", "enum": ["FBX", "GLB", "GLTF", "USD", "USDC", "USDA", "USDZ", "OBJ", "ABC", "STL", "PLY", "STEP", "IGES", "DXF", "3DM"],
                    "description": "Optional format (inferred from extension)."},
         "scale": {"type": "number", "description": "Optional uniform scale factor (default 1.0)."},
         "max_objects": {"type": "integer", "description": "Max imported objects (default 64, max 128)."},
         "max_vertices": {"type": "integer", "description": "Max imported vertices (default 250000, max 2000000)."}},
         "required": ["file"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_export_file", "title": "Export from a headless background file",
     "description": ("Export the open mode='background' scene beside the working .blend to any supported format "
                     "(GLB, GLTF, FBX, USD/USDC/USDA/USDZ, OBJ, ABC, STL, PLY, 3MF, DAE, DXF, X3D, PMX, STEP, IGES, "
                     "3DM, BLEND) or engine target (ROBLOX, GODOT, UNITY, UNREAL with preflight & readback)."),
     "inputSchema": {"type": "object", "properties": {
         "target": {"type": "string", "enum": ["ROBLOX", "GODOT", "UNITY", "UNREAL"],
                    "description": "Optional game engine target (preflight + preset)."},
         "format": {"type": "string", "enum": ["AUTO", "GLB", "GLTF", "FBX", "USD", "USDC", "USDA", "USDZ", "OBJ", "ABC", "STL", "PLY", "3MF", "DAE", "DXF", "X3D", "PMX", "STEP", "IGES", "3DM", "BLEND"],
                    "description": "Output format (AUTO: GLB for ROBLOX/GODOT, FBX for UNITY/UNREAL)."},
         "output": {"type": "string", "description": "Relative output filename inside working folder."},
         "selection_only": {"type": "boolean", "description": "Export only selected objects (default false)."},
         "overwrite": {"type": "boolean", "description": "Replace an existing output file atomically (default false)."}},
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
