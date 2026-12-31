# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Authoritative v3.3.0 Tier-0 tool surface & unambiguous routing rules (NO_NUMPY_OK).

Single source of truth for:
* Shared 9-tool Core 3D Tier-0 surface across built-in agents and Compact MCP;
* Built-in Tier-0 additions (19 total; angelo_apply_recipe deferred) and
  External MCP Compact (19 tools incl. job cancel + preview lifecycle, <= 18 KB);
* Demoted overlapping legacy read/write tools (retained in TOOL_MAP and
  ANGELO_MCP_MODE=full for 100% backward compatibility, never advertised as
  competing Tier-0 defaults);
* Crisp, byte-stable 'When to Use What' routing matrix injected beside the
  action signature card so Astra 6.3, Opus 5.5, Fable 5.2, and Neon make zero
  overlapping tool-selection errors.
"""

# 9 shared 3D tools present in BOTH built-in Tier-0 and External MCP Compact.
SHARED_CORE_3D_TOOLS = (
    "angelo_query",
    "angelo_measure",
    "angelo_view",
    "angelo_scene_program",
    "angelo_execute_python",
    "angelo_action_catalog_search",
    "angelo_agent_capabilities",
    "angelo_blender_api",
    "angelo_job_start",
)

# Built-in chat additions beyond the shared 9 tools (19 total; angelo_apply_recipe deferred).
BUILTIN_TIER0_EXTRA = (
    "angelo_job_cancel",
    "angelo_inspect_preview",
    "angelo_accept_preview",
    "angelo_discard_preview",
    "angelo_list_files",
    "angelo_read_file",
    "angelo_write_file",
    "angelo_delete_file",
    "angelo_read_reference",
    "angelo_memory_read",
)

BUILTIN_TIER0_TOOLS = SHARED_CORE_3D_TOOLS + BUILTIN_TIER0_EXTRA
BUILTIN_TIER0_SET = frozenset(BUILTIN_TIER0_TOOLS)

# External MCP Compact default (+14 lifecycle/file/import-export/delegation/lazy-call tools -> 23 tools total, <= 20 KB).
MCP_COMPACT_EXTRA = (
    "angelo_call_tool",
    "angelo_job_cancel",
    "angelo_inspect_preview",
    "angelo_accept_preview",
    "angelo_discard_preview",
    "angelo_open_file",
    "angelo_file_status",
    "angelo_import_file",
    "angelo_export_file",
    "angelo_close_file",
    "angelo_show",
    "angelo_answer_approval",
    "angelo_send",
    "angelo_status",
)

MCP_COMPACT_TOOLS = SHARED_CORE_3D_TOOLS + MCP_COMPACT_EXTRA
MCP_COMPACT_SET = frozenset(MCP_COMPACT_TOOLS)

# Legacy overlapping read tools replaced in Tier-0 by angelo_query / angelo_measure.
# Preserved in TOOL_MAP, validate_call, blender_tools.execute, and ANGELO_MCP_MODE=full.
DEMOTED_LEGACY_READ_TOOLS = frozenset({
    "angelo_inspect_scene",
    "angelo_scene_search",
    "angelo_scene_object",
    "angelo_scene_relationships",
    "angelo_scene_delta",
    "angelo_read_data",
    "angelo_scene_verify",
})

# Legacy v1 toy write tools replaced in Tier-0 by angelo_scene_program.
DEMOTED_LEGACY_WRITE_TOOLS = frozenset({
    "angelo_create_cube",
    "angelo_set_transform",
    "angelo_apply_batch",
})

# Low-frequency utility tools demoted from eager core to deferred capability lookup.
DEMOTED_UTILITY_TOOLS = frozenset({
    "angelo_delegate",
    "angelo_set_workspace_mode",
    "angelo_agent_metrics",
})

DEMOTED_LEGACY_TOOLS = DEMOTED_LEGACY_READ_TOOLS | DEMOTED_LEGACY_WRITE_TOOLS | DEMOTED_UTILITY_TOOLS

# Unambiguous per-tool routing contract: (tool_name, use_when, never_for).
ROUTING_MATRIX = (
    ("angelo_query",
     "Read scene summary, search objects, inspect handles/revisions/modifiers/materials/hierarchy, read scene settings, RNA data paths, .blend contents, or verify checks (batched 1-16 ops).",
     "3D geometric measurements/raycasts (use angelo_measure), visual look (use angelo_view), or mutations."),
    ("angelo_measure",
     "Compute evaluated 3D geometry math: world bounds, dimensions, pairwise distances, gap/overlap, ground contact, raycasts, manifoldness, area, or volume (batched 1-16 ops, optional assertions).",
     "Listing objects or reading RNA/materials (use angelo_query), aesthetics (use angelo_view), or mutations."),
    ("angelo_view",
     "Capture viewport/camera/reference renders to judge silhouette, proportions, framing, shading, UV checker, weights, or lighting.",
     "Exact coordinates/clearances (use angelo_measure) or fetching handles/revisions (use angelo_query)."),
    ("angelo_scene_program",
     "ALL native Angelo studio & Blender 3D mutations (1-128 ops, 1 Undo): anime/hair/character/garment studios, procedural builders (mesh_from_data, mesh_profile, mesh_heightfield, mesh_parametric, repeat, generate, scene_assemble), modifiers, nodes, compositor, materials, rigging, bone constraints, drivers, keyframes, physics, and operator_run.",
     "Read-only queries (angelo_query/angelo_measure), long background renders/bakes/exports (angelo_job_start), or arbitrary algorithms."),
    ("angelo_action_catalog_search",
     "Search all native angelo_scene_program actions, Angelo tools, Blender node types, or studio features (scope=ACTION|TOOL|NODE_TYPE|FEATURE, family_index=true) for exact schemas, routing hints, and valid minimal examples.",
     "Searching scene objects (angelo_query) or Blender Python APIs (angelo_blender_api)."),
    ("angelo_agent_capabilities",
     "Discover deferred specialized tool families (sculpt, rig_hand, engine, studio, flow, library, team), checks, recipes, and Angelo-only features.",
     "Looking up individual angelo_scene_program action arguments (use angelo_action_catalog_search)."),
    ("angelo_blender_api",
     "Inspect installed Blender 5.3 RNA classes, enums, writable paths, and bmesh/bpy APIs before writing Python, property_set, or operator_run.",
     "Reading live scene values (angelo_query data_path) or searching Angelo actions (angelo_action_catalog_search)."),
    ("angelo_job_start",
     "Start long-running background jobs: final file renders (still/animation), PBR map baking, physics/sim bakes, retopology, UV layout, and file exports (cancel with angelo_job_cancel).",
     "Quick viewport checks (angelo_view) or bounded scene edits (angelo_scene_program)."),
    ("angelo_execute_python",
     "Confined Blender Python ONLY for algorithms/APIs not covered by angelo_scene_program; use angelo.run([...]), angelo.query([...]), angelo.measure([...]) inside scripts for transactional native steps.",
     "Routine modeling, procedural primitives/profiles/loops/kits, scene reads, or bypassing approvals."),
)


def compact_routing_card(*, include_mcp=False):
    """Short, deterministic, cache-stable routing block placed beside the signature card."""
    lines = [
        "Tool routing (choose the single matching tool; never overlap):",
        "- READ scene state, handles/revisions, search, RNA paths, NODE_TYPE, .blend, checks -> angelo_query",
        "- MEASURE 3D bounds, dimensions, distances, gap/overlap, contact, raycast, manifold, UV -> angelo_measure",
        "- SEE visual appearance, lighting, silhouette, UV/weight overlays -> angelo_view",
        "- CREATE/EDIT/ASSEMBLE/GENERATE anything native (1-128 Angelo studio & Blender ops, 1 Undo) -> angelo_scene_program",
        "- LOOK UP action/tool/node/feature schemas or family_index -> angelo_action_catalog_search (scope=ACTION|TOOL|NODE_TYPE|FEATURE)",
        "- LOOK UP deferred specialized tool families / checks / recipes / FEATURES -> angelo_agent_capabilities",
        "- LOOK UP Blender 5.3 bpy/RNA/bmesh APIs -> angelo_blender_api",
        "- RUN / CANCEL long render, bake, retopology, or file export -> angelo_job_start, angelo_job_cancel",
        "- PREVIEW lifecycle (only after mode='PREVIEW') -> angelo_inspect_preview, angelo_accept_preview, angelo_discard_preview",
        "- CUSTOM algorithm outside catalog -> angelo_execute_python (use angelo.run/query/measure for native substeps)",
    ]
    if include_mcp:
        lines.extend([
            "- INVOKE any non-listed Angelo tool found via catalog_search(scope='TOOL') or agent_capabilities -> angelo_call_tool(tool, arguments)",
            "- MANAGE headless .blend files, FBX/GLB/OBJ/STL import/export & approvals -> angelo_open_file, angelo_file_status, angelo_import_file, angelo_export_file, angelo_close_file, angelo_show, angelo_answer_approval",
            "- DELEGATE open-ended task to Angelo's built-in agent -> angelo_send, angelo_status",
        ])
    else:
        lines.append(
            "- WORKSPACE text/project files -> angelo_list_files, angelo_read_file, angelo_write_file, angelo_delete_file"
        )
    lines.append(
        "Use returned o<n> handles for existing objects (observed revisions infer write_set/read_set automatically; "
        "never substitute bare names for handles); use $aliases for creations inside one program."
    )
    return "\n".join(lines)
