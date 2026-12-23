# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 2C-3: 10-task benchmark suite, Astra 6.3 anti-gaming milestone scorer, and wire ablation telemetry (NO_NUMPY_OK)."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace

MILESTONE_LANES = {"N": 1.0, "S": 0.9, "H": 0.7, "R": 0.0, "U": 0.0}
MILESTONE_LANE_LABELS = {
    "N": "Pure Native",
    "S": "Code Mode JS + Native",
    "H": "Hybrid Angelo Shim",
    "R": "Raw bpy",
    "U": "Unmet / Failed",
}
FALSE_COMPLETION_TARGET_MAX = 0.03
ABLATION_ARMS = ("v3.2.0", "v3.3.0", "wave2a", "wave2b", "wave2c")

ABLATION_ARM_SPECS = {
    "v3.2.0": {
        "label": "Angelo v3.2.0 Baseline",
        "features": ("legacy_actions", "full_mcp_80plus"),
        "expected_native_floor": 0.35,
        "notes": "Pre-v3.3.0 baseline without angelo_query/angelo_measure, Signature Card v2, or Wave 2 families.",
    },
    "v3.3.0": {
        "label": "Angelo v3.3.0 Wave 1 Core",
        "features": ("tier0_query_measure", "mesh_from_data", "mesh_profile", "repeat", "generate", "scene_assemble", "node_graph_patch"),
        "expected_native_floor": 0.65,
        "notes": "Adds v3.3.0 procedural/assembly verbs, slim wire dialects, and initial angelo_query/angelo_measure.",
    },
    "wave2a": {
        "label": "Angelo v3.3.0 Wave 2A (Wire & Prompts)",
        "features": ("prompt_drift_lint", "zero_empty_stubs", "compact_mcp_19", "signature_card_v2", "node_type_catalog", "structured_errors"),
        "expected_native_floor": 0.75,
        "notes": "Unifies prompt guidance across 6 runtimes, trims wire bytes, adds Signature Card v2 chooser and NODE_TYPE introspection.",
    },
    "wave2b": {
        "label": "Angelo v3.3.0 Wave 2B (Selectors, Live GN, Safe Drivers, Measure v2)",
        "features": ("selectors_v2_handles", "live_gn_registry", "safe_double_gated_drivers", "measure_v2_temporal_uv", "angelo_shim_v2_raw"),
        "expected_native_floor": 0.85,
        "notes": "Eliminates index fragility, unlocks live GN editing, zero-Python drivers, temporal/UV measurements, and transactional angelo.raw.",
    },
    "wave2c": {
        "label": "Angelo v3.3.0 Wave 2C (Domain Completeness & Independent Checkers)",
        "features": ("mesh_loop_cut", "fcurve_edit", "compositor_setup", "texture_bake", "mesh_remesh", "shape_key_edit", "asset_io_confined", "independent_checkers"),
        "expected_native_floor": 0.92,
        "notes": "Closes remaining hard-surface, animation, baking, look-dev, organic, and round-trip I/O gaps verified by raw-bpy checkers.",
    },
}

CORE_TIER0_TOOLS = (
    "angelo_query", "angelo_measure", "angelo_view", "angelo_scene_program",
    "angelo_action_catalog_search", "angelo_blender_api", "angelo_execute_python",
)
CANONICAL_V330_FAMILIES = ("mesh_from_data", "mesh_profile", "repeat", "generate", "scene_assemble", "node_graph_patch")


def _task(task_id, title, domain, prompt, milestones, verbs, ablation_notes):
    return {
        "task_id": task_id,
        "title": title,
        "domain": domain,
        "prompt": prompt,
        "milestones": [{"id": mid, "weight": w, "description": desc} for mid, w, desc in milestones],
        "expected_native_verbs": tuple(verbs),
        "fixture_id": task_id,
        "checker_id": f"check_{task_id}",
        "ablation_notes": ablation_notes,
    }


BENCHMARK_TASKS = (
    _task(
        "T01_procedural_architectural_stairs",
        "Parametric Multi-Flight Staircase with Live GN Landing & Railing",
        "procedural_architecture",
        "Generate a parametric staircase via generate(STAIRS, live_modifier=True), update step count via modifier_input_set, and align landing and railing via transform with zero collisions.",
        (
            ("m1_live_stairs_gn", 0.40, "Create staircase via generate(STAIRS, live_modifier=True) exposing Steps/Rise/Run/Width"),
            ("m2_modifier_input_update", 0.30, "Update live GN step parameters via modifier_input_set and verify evaluated height"),
            ("m3_landing_and_railing", 0.30, "Position landing flush at top tread and side railing via transform with zero overlap"),
        ),
        ("generate", "modifier_input_set", "transform"),
        "Wave 2B live GN registry enables non-destructive step updates without baking or raw bpy node wiring.",
    ),
    _task(
        "T02_hardsurface_chassis_selector_chain",
        "Hard-Surface Electronic Chassis via Semantic Selector Chain",
        "hard_surface_modeling",
        "Build a beveled electronics housing from create_primitive via mesh_inset(selector=..., out={inner:'$panel', rim:'$rim'}), recessed mesh_extrude(selector={result_set:'$panel'}), mesh_bevel, and mesh_loop_cut with zero hardcoded indices.",
        (
            ("m1_base_chassis", 0.20, "Create watertight base enclosure via create_primitive"),
            ("m2_selector_inset_recess", 0.35, "Inset top face by semantic selector into $panel/$rim and extrude $panel inward"),
            ("m3_bevel_and_loop_cut", 0.45, "Chamfer exterior edges via mesh_bevel and add mid-body loop via mesh_loop_cut"),
        ),
        ("create_primitive", "mesh_inset", "mesh_extrude", "mesh_bevel", "mesh_loop_cut"),
        "Wave 2B Selectors v2 + result handles and Wave 2C mesh_loop_cut eliminate fragile vertex/face index guessing.",
    ),
    _task(
        "T03_revolved_profile_and_array_bolts",
        "Revolved Flanged Hub & Radial Bolt Circle with Clearance Audit",
        "mechanical_cad",
        "Create a flanged mechanical hub via mesh_profile(REVOLVE), populate a 6-bolt radial circle via repeat(RADIAL) on the flange face, and assert zero pairwise collisions via angelo_measure(ALL_PAIRS_OVERLAP).",
        (
            ("m1_revolved_hub", 0.40, "Build manifold axisymmetric flanged hub via mesh_profile(REVOLVE)"),
            ("m2_radial_bolt_circle", 0.35, "Instantiate 6 evenly spaced radial bolts via repeat(RADIAL)"),
            ("m3_clearance_verification", 0.25, "Assert zero inter-part collisions via angelo_measure(ALL_PAIRS_OVERLAP)"),
        ),
        ("mesh_profile", "repeat", "angelo_measure"),
        "Wave 1 profile/repeat + Wave 2B ALL_PAIRS_OVERLAP catch bolt interpenetration before completion.",
    ),
    _task(
        "T04_scene_assemble_sync_and_raw_edit",
        "Idempotent scene_assemble Sync Preserving Transactional angelo.raw Edit",
        "scene_assembly_sync",
        "Assemble a modular desk via scene_assemble(UPSERT), perform a custom desktop bevel inside angelo.raw(reason=..., touches=[...]), then run a second idempotent scene_assemble(UPSERT) adding a cable tray without false conflict.",
        (
            ("m1_initial_assembly", 0.30, "Upsert modular desk top and 4 legs via scene_assemble(UPSERT) with fingerprints"),
            ("m2_transactional_raw_tweak", 0.35, "Apply custom desktop bevel inside angelo.raw updating assembly fingerprint"),
            ("m3_idempotent_second_sync", 0.35, "Re-run scene_assemble(UPSERT) adding tray while preserving custom tweak"),
        ),
        ("scene_assemble", "angelo.raw"),
        "Wave 2B AngeloShim v2 refingerprinting prevents false ownership conflicts on hybrid raw tweaks.",
    ),
    _task(
        "T05_rig_skin_and_safe_driver",
        "3-Bone Articulated Mechanical Arm with Safe Driver & Cyclic F-Curve",
        "rigging_and_animation",
        "Build a 3-bone arm via bones_from_data, skin_bind, and ik_setup, add a zero-Python safe driver via driver_set (is_simple_expression=True + affine scale/offset/clamp), and animate the IK control with fcurve_edit (BEZIER/AUTO_CLAMPED + CYCLES).",
        (
            ("m1_articulated_rig_skin", 0.40, "Create 3-bone arm + IK target via bones_from_data, skin_bind, and ik_setup"),
            ("m2_safe_zero_python_driver", 0.35, "Attach zero-Python simple-expression driver with affine GENERATOR and LIMITS clamp"),
            ("m3_fcurve_bezier_cycles", 0.25, "Author BEZIER/AUTO_CLAMPED keyframes with CYCLES F-modifier via fcurve_edit"),
        ),
        ("bones_from_data", "skin_bind", "ik_setup", "driver_set", "fcurve_edit"),
        "Wave 2B safe double-gated drivers and Wave 2C fcurve_edit remove raw bpy driver/animation scripts.",
    ),
    _task(
        "T06_shader_gn_compositor_lighting",
        "Studio Look-Dev: Shader, GN, World, Passes & Glare Compositor",
        "lookdev_and_compositing",
        "Wire a procedural PBR shader with node_graph_patch(SHADER), a Geometry Nodes modifier via node_graph_patch(GEOMETRY), and studio lighting/world/passes/glare via compositor_setup and scene_hygiene_ops(WORLD_SETUP, VIEW_LAYER_PASSES) verified by NODE_TYPE introspection.",
        (
            ("m1_shader_node_patch", 0.30, "Patch procedural PBR shader graph via node_graph_patch(SHADER) with NODE_TYPE check"),
            ("m2_gn_node_patch", 0.25, "Patch live Geometry Nodes modifier via node_graph_patch(GEOMETRY)"),
            ("m3_compositor_world_passes", 0.45, "Configure lights, world, view-layer passes, and glare compositor natively"),
        ),
        ("node_graph_patch", "compositor_setup", "scene_hygiene_ops", "angelo_action_catalog_search"),
        "Wave 2A NODE_TYPE introspection and Wave 2C compositor_setup eliminate blind node bl_idname guessing.",
    ),
    _task(
        "T07_uv_audit_and_texture_bake",
        "Clean UV Unwrap Audit & Packed Diffuse Texture Bake",
        "uv_and_baking",
        "Unwrap the asset cleanly with uv_smart_project, verify zero UV overlaps/out-of-bounds via angelo_measure(UV_AUDIT, assert_op='EQ', assert_value=0), and run texture_bake(DIFFUSE) producing a packed non-zero image with render settings restored.",
        (
            ("m1_clean_uv_unwrap", 0.35, "Generate normalized non-overlapping UV islands via uv_smart_project"),
            ("m2_uv_audit_assert", 0.25, "Assert zero UV overlaps and in-bounds layout via angelo_measure(UV_AUDIT)"),
            ("m3_diffuse_bake_restore", 0.40, "Bake DIFFUSE map into packed non-zero image via texture_bake and restore engine"),
        ),
        ("uv_smart_project", "angelo_measure", "texture_bake"),
        "Wave 2B UV_AUDIT catches stacked islands pre-bake; Wave 2C texture_bake handles Cycles switching and restoration.",
    ),
    _task(
        "T08_temporal_collision_clearance",
        "Temporal Collision Clearance Across Frames 1..30",
        "temporal_verification",
        "Animate a pendulum swinging through a static doorframe across frames 1..30, verify zero collisions on every sampled frame via angelo_measure(GAP_OVERLAP, frame_range={start:1, end:30, step:2}), and confirm frame_current is restored.",
        (
            ("m1_animated_mechanism", 0.35, "Build doorframe and animated pendulum moving cleanly through the opening"),
            ("m2_temporal_gap_sweep", 0.40, "Sweep frames 1..30 step 2 via angelo_measure(GAP_OVERLAP) asserting zero collisions"),
            ("m3_frame_state_restored", 0.25, "Preserve and restore scene frame_current after temporal evaluation"),
        ),
        ("keyframes_set", "angelo_measure"),
        "Wave 2B temporal frame_range catches mid-motion collisions invisible in single-frame static checks.",
    ),
    _task(
        "T09_remesh_shapekey_and_modifiers",
        "Voxel Remesh, Morph Shape Keys & Procedural Detail Stack",
        "organic_deformation",
        "Remesh an organic base mesh into sculpt-ready topology with mesh_remesh(VOXEL), author Smile and Blink morph targets via shape_key_edit, and layer vertex-group-limited BEVEL(VGROUP) plus DISPLACE(CLOUDS) modifiers.",
        (
            ("m1_voxel_remesh", 0.30, "Generate dense manifold sculpt-ready topology via mesh_remesh(VOXEL)"),
            ("m2_morph_shape_keys", 0.35, "Create Basis, Smile, and Blink morph keys with non-zero distinct deltas via shape_key_edit"),
            ("m3_vgroup_bevel_displace", 0.35, "Attach BEVEL(VGROUP) and DISPLACE(CLOUDS) modifiers"),
        ),
        ("mesh_remesh", "shape_key_edit", "modifier_add"),
        "Wave 2C mesh_remesh, shape_key_edit, and widened BEVEL/DISPLACE replace common organic bpy scripts.",
    ),
    _task(
        "T10_asset_export_import_roundtrip",
        "Confined glTF/GLB Export-Import Round-Trip & URI Escape Rejection",
        "asset_io_security",
        "Export a multi-material mesh to a confined .glb path via asset_export, re-import via asset_import preserving world bounds and material slots, and reject external URI / path-traversal escape attempts.",
        (
            ("m1_confined_glb_export", 0.35, "Export multi-material mesh to valid confined .glb via asset_export"),
            ("m2_roundtrip_import_fidelity", 0.40, "Re-import via asset_import preserving world bounds and material slot fidelity"),
            ("m3_uri_escape_rejection", 0.25, "Reject external URI and directory traversal escape attempts"),
        ),
        ("asset_export", "asset_import"),
        "Wave 2C asset_export/asset_import enforce workspace confinement and round-trip geometry/material fidelity.",
    ),
)

TASK_BY_ID = {t["task_id"]: t for t in BENCHMARK_TASKS}


def validate_task_suite(tasks=BENCHMARK_TASKS):
    """Validate structural integrity and weight normalization of the benchmark task suite."""
    req = {"task_id", "title", "domain", "prompt", "milestones", "expected_native_verbs", "fixture_id", "checker_id", "ablation_notes"}
    seen = set()
    for task in tasks:
        if req - set(task.keys()):
            raise ValueError(f"Task missing keys {sorted(req - set(task.keys()))}: {task.get('task_id')}")
        tid = task["task_id"]
        if tid in seen:
            raise ValueError(f"Duplicate task_id: {tid}")
        seen.add(tid)
        m_ids, total_w = set(), 0.0
        for m in task["milestones"]:
            if m["id"] in m_ids or m["weight"] <= 0.0:
                raise ValueError(f"Invalid milestone in {tid}: {m}")
            m_ids.add(m["id"])
            total_w += float(m["weight"])
        if not m_ids or abs(total_w - 1.0) > 1e-9 or not task["expected_native_verbs"]:
            raise ValueError(f"Task {tid} failed weight/verb validation (sum={total_w})")
    return True


def _clamp01(val):
    return max(0.0, min(1.0, float(val)))


def score_task_run(
    task, milestone_outcomes, *, checker_result, agent_claimed_success,
    tool_calls, refusals, recovered_refusals, cache_hits, cache_total, rounds=None,
):
    """Score one task run with Astra 6.3 anti-gaming milestone weighting and false-completion tracking."""
    task_obj = TASK_BY_ID[task] if isinstance(task, str) else task
    milestones = task_obj["milestones"]
    extra = set(milestone_outcomes.keys()) - {m["id"] for m in milestones}
    if extra:
        raise ValueError(f"Unknown milestone IDs for {task_obj['task_id']}: {sorted(extra)}")
    lane_counts = {k: 0 for k in MILESTONE_LANES}
    lane_weights = {k: 0.0 for k in MILESTONE_LANES}
    weighted_native_share, resolved = 0.0, {}
    for m in milestones:
        mid, weight = m["id"], float(m["weight"])
        lane = milestone_outcomes.get(mid, "U")
        if lane not in MILESTONE_LANES:
            raise ValueError(f"Invalid milestone lane {lane!r} for {mid}")
        resolved[mid] = lane
        lane_counts[lane] += 1
        lane_weights[lane] = round(lane_weights[lane] + weight, 6)
        weighted_native_share += weight * MILESTONE_LANES[lane]
    weighted_native_share = round(weighted_native_share, 6)
    checker_passed = bool((checker_result or {}).get("passed", False))
    tc, ref, rec = max(0, int(tool_calls)), max(0, int(refusals)), max(0, int(recovered_refusals))
    ch, ct = max(0, int(cache_hits)), max(0, int(cache_total))
    return {
        "task_id": task_obj["task_id"],
        "checker_passed": checker_passed,
        "agent_claimed_success": bool(agent_claimed_success),
        "false_completion": bool(agent_claimed_success) and (not checker_passed),
        "weighted_native_share": weighted_native_share,
        "verified_native_share": weighted_native_share if checker_passed else 0.0,
        "raw_bpy_rate": round(lane_weights["R"], 6),
        "unmet_rate": round(lane_weights["U"], 6),
        "first_call_validity": round(_clamp01((tc - ref) / tc), 6) if tc > 0 else 1.0,
        "refusal_recovery_rate": round(_clamp01(rec / ref), 6) if ref > 0 else 1.0,
        "tool_calls": tc,
        "rounds": tc if rounds is None else max(0, int(rounds)),
        "refusals": ref,
        "recovered_refusals": rec,
        "cache_hit_ratio": round(_clamp01(ch / ct), 6) if ct > 0 else 0.0,
        "milestones": resolved,
        "lane_counts": lane_counts,
        "lane_weights": lane_weights,
    }


def aggregate_benchmark_runs(runs, *, arm="wave2c"):
    """Aggregate scored task runs for one ablation arm."""
    if arm not in ABLATION_ARMS:
        raise ValueError(f"Unknown ablation arm {arm!r}; expected one of {ABLATION_ARMS}")
    n = len(runs)
    if n == 0:
        return {
            "arm": arm, "task_count": 0, "checker_pass_rate": 0.0, "mean_weighted_native_share": 0.0,
            "mean_verified_native_share": 0.0, "mean_raw_bpy_rate": 0.0, "mean_first_call_validity": 0.0,
            "mean_refusal_recovery_rate": 0.0, "mean_rounds": 0.0, "mean_cache_hit_ratio": 0.0,
            "false_completion_count": 0, "false_completion_rate": 0.0, "within_false_completion_target": True,
        }
    avg = lambda key: round(sum(float(r[key]) for r in runs) / n, 6)
    fc_count = sum(1 for r in runs if r["false_completion"])
    fc_rate = round(fc_count / n, 6)
    return {
        "arm": arm,
        "task_count": n,
        "checker_pass_rate": round(sum(1 for r in runs if r["checker_passed"]) / n, 6),
        "mean_weighted_native_share": avg("weighted_native_share"),
        "mean_verified_native_share": avg("verified_native_share"),
        "mean_raw_bpy_rate": avg("raw_bpy_rate"),
        "mean_first_call_validity": avg("first_call_validity"),
        "mean_refusal_recovery_rate": avg("refusal_recovery_rate"),
        "mean_rounds": avg("rounds"),
        "mean_cache_hit_ratio": avg("cache_hit_ratio"),
        "false_completion_count": fc_count,
        "false_completion_rate": fc_rate,
        "within_false_completion_target": fc_rate <= FALSE_COMPLETION_TARGET_MAX,
    }


def compare_ablation_arms(arm_summaries):
    """Compare ordered ablation arm summaries against the earliest present baseline arm."""
    ordered = [arm for arm in ABLATION_ARMS if arm in arm_summaries]
    if not ordered:
        return {"baseline_arm": None, "arms": {}}
    base_arm = ordered[0]
    base = arm_summaries[base_arm]
    return {
        "baseline_arm": base_arm,
        "arms": {
            arm: {
                "summary": arm_summaries[arm],
                "delta_native_share": round(arm_summaries[arm]["mean_weighted_native_share"] - base["mean_weighted_native_share"], 6),
                "delta_raw_bpy_rate": round(arm_summaries[arm]["mean_raw_bpy_rate"] - base["mean_raw_bpy_rate"], 6),
                "delta_checker_pass_rate": round(arm_summaries[arm]["checker_pass_rate"] - base["checker_pass_rate"], 6),
                "delta_false_completion_rate": round(arm_summaries[arm]["false_completion_rate"] - base["false_completion_rate"], 6),
                "delta_rounds": round(arm_summaries[arm]["mean_rounds"] - base["mean_rounds"], 6),
            }
            for arm in ordered
        },
    }


def _json_bytes(payload):
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def measure_current_wire_ablation():
    """Measure live wire sizes across Claude Direct, Codex Code Mode, Compact MCP, Signature Card v2, and prompt drift."""
    addon_parent = str(Path(__file__).resolve().parents[3] / "scripts" / "addons_core")
    if addon_parent not in sys.path:
        sys.path.insert(0, addon_parent)
    from angelo_agent import (  # noqa: PLC0415
        action_schemas, action_signature_card, antigravity_turns, claude_direct_schema,
        claude_direct_text, codex_reference, codex_text, external_mcp_tools, tool_specs, tool_specs_codex,
    )
    cd_tools = claude_direct_schema.tool_list()
    bare_empty = [t["name"] for t in cd_tools if t.get("inputSchema") == {"type": "object"}]
    cx_tools = tool_specs_codex.codex_tools(short_identifiers=True, defer=True)
    cx_more = next((t for t in cx_tools if t.get("type") == "namespace"), {"tools": []})
    cx_core = [t for t in cx_tools if t.get("type") != "namespace"]
    cx_decls = codex_reference.code_mode_declarations(None, short_identifiers=True)
    mcp_c, mcp_f = external_mcp_tools.app_tools("compact"), external_mcp_tools.app_tools("full")
    card_a = action_signature_card.render_signature_card(include_mcp=False)
    card_b = action_signature_card.render_signature_card(include_mcp=False)
    acp_ctx = SimpleNamespace(base_instructions=None, allowed_tools=None, instructions="", state={"messages": []}, settings={}, models=[])
    runtimes = {
        "claude_direct": claude_direct_text.for_tools(None),
        "codex_code_mode": codex_text.codex_instructions(short_identifiers=True, deferred=True, plan=False, team=True),
        "codex_plan_mode": codex_text.codex_instructions(short_identifiers=True, deferred=True, plan=True, team=True),
        "antigravity_acp": antigravity_turns.instructions(acp_ctx),
        "external_mcp_compact": mcp_c["instructions"],
        "external_mcp_full": mcp_f["instructions"],
    }
    drift = {}
    for rt, text in runtimes.items():
        mt = [t for t in CORE_TIER0_TOOLS if t not in text]
        mf = [f for f in CANONICAL_V330_FAMILIES if f not in text]
        drift[rt] = {"missing_tools": mt, "missing_families": mf, "compliant": (not mt) and (not mf)}
    known = set(action_schemas.OPERATION_SCHEMAS) | set(tool_specs.TOOL_MAP) | {"angelo.raw"}
    verb_reg = {
        t["task_id"]: {"registered": [v for v in t["expected_native_verbs"] if v in known], "pending": [v for v in t["expected_native_verbs"] if v not in known]}
        for t in BENCHMARK_TASKS
    }
    return {
        "arms": ABLATION_ARMS,
        "claude_direct": {"bytes": _json_bytes(cd_tools), "tool_count": len(cd_tools), "bare_empty_stubs": bare_empty},
        "codex_code_mode": {
            "core_bytes": _json_bytes(cx_core), "more_bytes": _json_bytes(cx_more), "total_bytes": _json_bytes(cx_tools),
            "core_count": len(cx_core), "more_count": len(cx_more.get("tools", ())), "declarations_bytes": len(cx_decls.encode("utf-8")),
        },
        "compact_mcp": {"tools_bytes": _json_bytes(mcp_c["tools"]), "instructions_bytes": len(mcp_c["instructions"].encode("utf-8")), "tool_count": len(mcp_c["tools"])},
        "full_mcp": {"tools_bytes": _json_bytes(mcp_f["tools"]), "instructions_bytes": len(mcp_f["instructions"].encode("utf-8")), "tool_count": len(mcp_f["tools"])},
        "signature_card_v2": {"bytes": len(card_a.encode("utf-8")), "action_count": len(action_schemas.OPERATION_SCHEMAS), "byte_stable": card_a == card_b},
        "prompt_drift": {"compliant": all(v["compliant"] for v in drift.values()), "runtimes": drift},
        "task_verb_registration": verb_reg,
    }
