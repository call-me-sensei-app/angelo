# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The byte budgets of what a model reads, with the measured reason for every change.

``test_native_plan_schema.py`` checks them. A budget moves only with a toolset
entry that states the measured size (doc/angelo/agent_integration.rst).
"""

# The Claude plan schema (compact JSON).
# Lowered 51,500 -> 50,200 with toolset 35: the plan lost its string length limits, which the host
# enforces (51,162 -> 49,859 B, measured; agent_integration.rst, "Toolset 35").
# Raised 50,200 -> 50,500 with toolset 36: angelo_read_data's exact variant with its path and depth
# notes (+565 B) and the deferred name angelo_blend_file (+20 B) took the plan 49,859 -> 50,444 B,
# measured (agent_integration.rst, "Toolset 36"). Exact because a lookup round before its first use
# costs what the read saves.
# Raised 50,500 -> 50,750 with toolset 37: angelo_view's region (four bounded numbers), image and frame
# and its LIT and RENDERED shadings took the plan 50,444 -> 50,700 B, measured (agent_integration.rst,
# "Toolset 37"). Exact because a region or a finished picture is asked for in the plan that looks; a
# lookup round before it would cost more than these 256 B.
# Unchanged with toolset 39: angelo_view's new pictures (+135 B) and property_set's shared (+32 B) took the
# plan 50,575 -> 50,742 B, measured (agent_integration.rst, "Toolset 39"); 8 B are left.
# Raised 50,750 -> 50,980 within toolset 39, measured 50,968 B:
# - bevel-and-shade's apply_scale and its one-line note (+147 B; 50,742 -> 50,889 alone). Without it a plan left a
#   non-uniformly scaled cube's bevel stretched instead of applying the scale first.
# - property_set's scene camera also takes {"object": handle}, the form of every other object pointer (+79 B;
#   50,742 -> 50,821 alone). Claude Code's schema check refused that form otherwise, each time costing a round and
#   about 3.7k written tokens of its error.
# Lowered 50,980 -> 50,810 within toolset 39 (schema consistency; widening and an equivalent rewrite only),
# measured 50,968 -> 50,807 B:
# - every typed object pointer also takes {"object": handle}, no check requires tolerance, a material_values
#   check states any of its values and the deferred-kind variant takes no target (-92 B together);
# - angelo_agent_capabilities takes names with every family, recipe ids included (+3 B);
# - tagged unions written as if/then (tagged_unions), so a mismatch names its field (-72 B): the same plans.
# agent_execution.rst, "Referring to objects, data and values"; agent_integration.rst, "Toolset 39".
# Raised 50,810 -> 51,170 within toolset 39, measured 50,807 -> 51,162 B: keyframe_insert's parameters are a
# union by channel, so a scale key is bounded as a transform's scale (1,000; action_object refuses any larger
# result) and a location or rotation key keeps 100,000 (+363 B); the simple-animation recipe keys location and
# rotation (-8 B), as its scale variant would cost 0.4-1.4 KB.
# Raised 51,170 -> 51,760 within toolset 39, measured 51,163 -> 51,749 B: camera_create and light_create take
# orbit, a placement around look_at in the scene camera's frame that the host resolves to an exact location before
# approval, with its one-line note (+586 B: the shared $def, two references and the $defs letters it moves).
# Without it plans put a rim light at world +Y, not behind the subject as the camera sees it
# (agent_integration.rst, "Toolset 39").
# Raised 51,760 -> 54,450 within toolset 39, measured 51,749 -> 54,443 B: batch is exact in Claude's plan with its
# placement note as the description (+2,748 B; plan_kinds.CLAUDE_REPEAT_ACTIONS), and fit-dimensions' scale bounds
# default to the widest a transform takes, so only dimensions is required (-54 B). Plans that had batch named only
# wrote one create_primitive per repeated part rather than look batch up; the same plans re-encoded are about 225
# output tokens shorter (performance.rst, "Plan output tokens"). The bytes are read from the prompt cache.
# Raised 54,450 -> 54,460 within toolset 39, measured 54,443 -> 54,455 B: mesh_bend's name among the deferred kinds
# (+12 B). Claude's plan carries an arch as a reviewed script in the same plan, without a round, so the kind stays
# deferred there; the Codex reference states it (performance.rst, "One-shot rounds").
# Raised 54,460 -> 55,170 within toolset 39, measured 54,455 -> 55,164 B: mesh_bend is exact in Claude's plan with
# BEND_NOTE as its parameters' description (+709 B: its schema and the 272-byte note;
# plan_kinds.CLAUDE_EVERYDAY_ACTIONS). Named only, a plan usually wrote an arch as a script; stated, it bends the
# parts with mesh_bend and no script, in fewer seconds and output tokens (performance.rst, "Claude's plan states
# mesh_bend"). Every Codex surface is unchanged. The bytes are read from the prompt cache.
# Raised 55,170 -> 55,540 within toolset 39, measured 55,164 -> 55,531 B: angelo_execute_python takes base and edits,
# a patch of an earlier script by the id its result names, with a one-line description on base (+351 B), and
# angelo_script, which returns a script's code, is named among the deferred tools (+16 B). Without them a model lost
# a script's text between calls or re-sent a whole script for a one-line fix (agent_execution.rst, "Scripts by id").
# Raised 55,540 -> 55,800 within toolset 40, measured 55,203 -> 55,797 B (+594): angelo_view's views take a free
# camera {location, look_at, lens | ortho_scale, reference} with the views field's note, up to six when each pairs
# with an attached image. Without it a model saw the scene only from axes, its viewport or the scene camera, and
# could not look from a reference picture's own viewpoint (performance.rst, "Free cameras"). Every earlier call
# still validates.
# Raised 55,800 -> 55,980 within toolset 40, measured 55,797 -> 55,975 B (+178): a reference pair's compare (OVERLAY
# over the view, OUTLINE with both outlines and their distances) and the MATCAP, CURVATURE and DEPTH looks. Without
# them a model judged a likeness from two pictures side by side and only in fixed Workbench light; the face and hair
# tests' 2 mm tolerance is 5 px at their framing (doc/angelo/oneshot_tests.rst, "Grader uncertainty").
# Raised 55,980 -> 56,080, measured 55,975 -> 56,076 B: the animated read-back (+101 B).
# Raised 56,080 -> 56,100, measured 56,076 -> 56,092 B (+16 in the note, JSON-escaped): batch_spec's PLACEMENT_NOTE
# says a copy of a name without a number takes Blender's suffix ("Pier, Pier.001"), which batch now gives instead of
# 'Pier 2'. 'Name 2' could be another name than the one the person asked for.
# Raised 56,100 -> 56,160, measured 56,092 -> 56,156 B (+64): the three deferred web export tools' names and
# angelo_view's image WEB (doc/angelo/web_export.rst, toolset 42).
# Raised 56,160 -> 56,230, measured 56,156 -> 56,226 B (+70) with parallel edit ON as shipped (a capable machine,
# nothing forced; coverage_prefix.py --parallel-on): the three angelo_workers_* names among the deferred tools
# (toolset 43). The budget holds the shipped request: test_native_plan_schema measures it ON and OFF.
# Raised 56,230 -> 56,400 within toolset 43, measured 56,226 -> 56,394 B (+168, about 87 tokens, cached) with parallel
# edit ON: the optional ``patch`` field (plan_patch), RFC 6902 steps on the plan the host just rejected or stopped.
# Without it a Claude correction resent the whole plan, 2.1-8.3k output tokens and about 20 s, to change one operation
# (8 of 18 rounds lost in current parallel trials, LANE-g2 count, 2026-10-25). Codex requests are unchanged.
# Raised 56,400 -> 56,550 when both 1.0.6 families met (toolset 44), measured 56,394 -> 56,540 B with parallel edit
# ON (56,470 OFF): hand rigging's six deferred angelo_rig_hand_* names, +146 B as on its own branch (hand_rigging.rst).
# Raised 56,550 -> 57,080, measured 56,540 -> 57,068 B with parallel edit ON (56,470 -> 56,998 OFF, +528): the core
# kinds whose flat schema offers every field to every mode while the validator refuses another mode's state which
# fields each mode takes, generated from the validator's own table (kind_notes, mode_fields.statement): marker_edit
# on its parameters (+182 B), camera and light settings by projection/light_type on their shared settings (+126 and
# +220 B). Without it a plan that followed the schema (marker_edit REMOVE with a name, a SUN light with a radius) was
# refused and lost a correction round (1.0.7 bug sweep; job_spec.fields_by_kind is the same rule). Cached bytes.
# Raised 57,080 -> 57,130 with toolset 45, measured +48 B OFF (56,998 -> 57,046; 57,116 ON): the Angelo
# Library's two deferred angelo_library_* names (library.rst, "Agent tools"); their schemas load on first use.
# Raised 57,130 -> 57,140 (maintainer ruling, 2026-10-31: the UV checker look ships in 1.0.8 with its prompt bytes),
# measured +13 B (57,046 -> 57,059 OFF; 57,129 ON): angelo_view's UV_CHECKER shading (doc/angelo/uv_checker.rst,
# "Agents").
# Raised 57,140 -> 57,170 with toolset 46 (1.0.8), measured 57,129 -> 57,161 B ON (57,059 -> 57,091 OFF, +32): the
# deferred name angelo_app_feature and FEATURES among angelo_agent_capabilities' families. Without them the agent
# could neither say where an Angelo feature is nor turn the engine live link on (feature_guide, features.rst).
# Raised 57,170 -> 57,190 with toolset 47 (1.0.9), measured 57,161 -> 57,185 B ON (57,091 -> 57,115 OFF, +24): the
# deferred name angelo_skeleton_check (engine_skeleton.rst); its schema loads on first use. Voice threads never
# declare it (tool_specs.dynamic_tools), so DECLARED_TOOLS_BUDGET_BYTES is unchanged (106,790 B measured).
# Raised 57,170 -> 57,210 with toolset 49 (1.0.9), measured 57,161 -> 57,203 B ON (57,091 -> 57,133 OFF, +42): the
# engine preflight's two deferred names (angelo_engine_check, angelo_engine_fix; engine_preflight.rst); their schemas
# load on first use.
# Raised 57,190 -> 57,220 with toolset 48 (1.0.9), measured 57,185 -> 57,211 B ON (57,115 -> 57,141 OFF, +26): the
# deferred name angelo_game_ready_check (game_ready_check.rst); its schema loads on first use.
# Raised 57,170 -> 57,220 with toolset 47 (1.0.9), measured 57,161 -> 57,210 B ON (57,091 -> 57,140 OFF, +49): the
# deferred names angelo_engine_link_status and angelo_engine_link (engine_link.rst, "The agent"); their schemas load
# on first use. Without them the agent can't push, save or read a link the person turned on except by scripts.
# Toolsets 47-50 were measured on their own branches; together, measured on 1.0.9's merged tree: 57,302 B ON, the sum
# of their deltas over 1.0.8's 57,161 (+24 +26 +42 +49).
# Raised 57,310 -> 57,330 with toolset 51, measured 57,302 -> 57,316 B ON (57,232 -> 57,246 OFF, +14): the deferred
# name angelo_goal (goal_mode.rst); its schema loads on first use, when a person asks for a goal.
# Raised 57,330 -> 57,340 with toolset 55 (2.0.0), measured 57,316 -> 57,334 B ON (57,246 -> 57,264 OFF, +18): the
# deferred name angelo_download (downloads.rst); its schema loads on first use. Agent scripts have no network, so
# without it the agent cannot bring a file from the web into the project at all.
# Raised 57,340 -> 57,350 with toolset 59 (2.1.0), measured on the merged tree 57,334 -> 57,348 B ON (57,264 -> 57,278 OFF, +14): the
# deferred name angelo_plan (plan_mode.rst); its schema loads on first use, when a person asks to plan first.
# Raised 57,350 -> 57,380 with toolset 60 (2.1.0), measured on the merged tree 57,348 -> 57,372 B ON (57,278 -> 57,302
# OFF, +24): the deferred name angelo_context_folder (agent_chat.rst, "Folder as context"); its schema loads on first
# use, only in a chat with a folder attached (the branch measured the same +24 over toolset 58).
# Raised 57,380 -> 57,410 with toolset 61 (2.1.0), measured 57,372 -> 57,402 B ON (+30): the deferred name
# angelo_context_folder_write (agent_chat.rst, "Folder as context"); its schema loads on first use, only in a chat with
# a working folder. Without it the agent can't leave notes or a checklist in the person's folder except by scripts,
# which have no write access there.
# Raised 57,410 -> 57,440 with toolset 63 (2.2.0, renumbered at integration), measured 57,402 -> 57,427 B ON (57,332 -> 57,357 OFF, +25): the deferred
# name angelo_attachment_file (agent_chat.rst, "Using an attachment in the scene"); its schema loads on first use, named
# by the turn that carries attachments. Without it an attached file reached the model's eyes but never the scene: a
# script that opened the chat's copy was refused (agent scripts can't open Angelo's state).
# Raised 57,440 -> 57,460 with toolset 66 (2.2.0, native-fbx; renumbered at integration), measured 57,427 -> 57,450 B
# ON (57,357 -> 57,380 OFF, +23): the deferred name angelo_engine_export (engine_export.rst); its schema loads on first
# use. Without it an engine export was a script of the exporter with guessed options and no read-back
# (engine_export.rst, "Agent").
# Raised 57,460 -> 58,640 with toolset 67 (v2.3.0 integrated F5final17 + Wave 2 + 2.5, measured 58,547 B OFF / 58,617 B ON):
# semantic face selector fields (incl. strict inequality flags), parametric PIPE primitive, 4 deferred modeling kinds
# (object_align, mesh_boolean, pattern_linear, pattern_radial), 2 spatial checks (mesh_section, mesh_clearance),
# 6 deferred anime ops, hand_grab_prop + angelo_rig_hand_grab, and 3 shape key ops + shape_key_audit.
# Default lean plan schema envelope stays <= 2,800 B (2,664 B OFF / 2,734 B ON).
# Raised 58,640 -> 59,120 with v2.3.0 Wave 4 Top-8 deferred ops (+150 B), Track 5 round-trip eliminators (+209 B),
# and 6 Anime Character Pipeline deferred kinds (+120 B; measured 59,032 B).
# Wave 5 adds anim_layer (+13 B) and 3 wrapped kinds body_pose, root_motion_extract, rig_retarget (+49 B; wrapped_ops.rst).
# Default lean plan schema envelope stays UNCHANGED <= 2,800 B (2,664 B OFF / 2,734 B ON; +0 B).
# v2.4.0 Track 1 Stylized Hair Toolkit (+4 deferred kinds: measured 59,263 B legacy ON; lean stays <= 2,800 B, +0 B).
# v2.4.0 Track 2 Clothing Refit (+3 deferred kinds: cloth_refit_avatar/clipping_fix/export_toggle;
# measured 59,339 B legacy ON; lean stays 2,664 B OFF / 2,734 B ON, +0 B).
# v2.5.0 integrated (+28 deferred kinds -> 131 total: 7 core, 124 deferred; Garment Studio, Patterns/Retopo,
# Procedural Garment Shell, Deformable Physics, Wrinkle Maps, Char Precision, Takes, Light Mixer, Animator Pack,
# Tactile Hand Feel, Puppet Pose, Volume SDF, Parametric Array, Metric UV):
# measured 59,749 B legacy OFF / 59,819 B legacy ON; lean stays 2,685 B OFF / 2,755 B ON (+0 B).
# v3.0.0 integrated (+72 deferred action kinds -> 203 total: 7 core, 196 deferred; Jewelry Studio, CAD/BIM/IFC,
# Game Dev Pipeline, Sparse Smoke/Fire & PBF Liquid, OpenUSD/Batch/Engine Bridges, Mesh-to-Hair, Foliage,
# Layered 3D PBR/OpenPBR/MaterialX/POM, MoGraph Fields, Pro Scene, Voxel Skinning, Flesh, Time Editor,
# Pose Connector, Motion Combo, Multi-Physics/Fracture, Neural Deformer, VRM/Extra Exports, Blockout Video):
# measured 61,262 B legacy (+1,443 B = ~20 B/kind for +72 deferred names); lean stays 2,685 B OFF / 2,755 B ON (+0 B).
# v3.2.0 Pillar 1 (+post and +rollback on angelo_scene_program & angelo_execute_python):
# measured 61,372 B OFF / 61,442 B ON (+110 B); lean stays 2,685 B OFF / 2,755 B ON (+0 B);
# lean instructions measured 37,002 B ON (+2 B).
# v3.3.0 Coding-Agent Optimization (toolset 71: +22 action kinds -> 233 total; +3 tools angelo_query,
# angelo_measure, angelo_action_catalog_search deferred in legacy plan and Tier-0 core in Direct/MCP compact):
# measured 61,960 B legacy OFF / 62,030 B ON; lean 2,748 B OFF / 2,818 B ON; lean instructions 40,983 B ON.
# v4.0.0 Wave 1 + Wave 2 (+17 studio action kinds -> 284 total) + Agent Discovery (toolset 73: Unreal 5.9 ANGELO_UNREAL +
# BUILTIN_STUDIO_SUMMARY + scope=FEATURE/FEATURES): legacy plan measured 63,327 B; lean 2,748 B OFF / 2,818 B ON;
# lean instructions measured 41,252 B ON.
# v4.0.0 toolset 87 (+34 deferred action kinds -> 318 total: Wave 3, Puppet 2.5D, 3DGS Rig, Decals/Weathering,
# Motion Ref Deck, Cornea Eye, Painterly Foliage, Body Jiggle, GNM Body/Video MoCap, Compact .blend/.angelo,
# Twist/Foot/Hair Multiview, TreeGen 2,137sp, CAD/BIM Remodel, Low-LoD SubD, Unified Headless MCP, Photo Peel,
# VFX Shot, Procedural Crowds & 3D Painterly Brushstrokes): legacy plan measured 63,972 B OFF / 64,042 B ON;
# lean plan unchanged at 2,748 B OFF / 2,818 B ON; lean instructions measured 41,304 B + 525 B lead = 41,829 B ON.
PLAN_BUDGET_BYTES = 64200
LEAN_PLAN_BUDGET_BYTES = 2850
CLAUDE_LEAN_INSTRUCTION_BUDGET_BYTES = 42000
# Claude's instructions with the plan.
# Raised 10,680 -> 10,720: the background-job sentence took the instructions 10,617 -> 10,714 B
# (+97, measured; long_jobs.rst, "Model-visible bytes").
# Raised 10,720 -> 10,840 with toolset 35: what a script error returns and what rolled_back means
# replaced "A script error may leave partial changes" (10,714 -> 10,833 B, +119, measured).
# Raised 10,840 -> 11,110 with toolset 36: the live-read sentence took them 10,833 -> 11,101 B
# (+268, measured).
# Raised 11,110 -> 11,830 with toolset 37: the view guidance names LIT and RENDERED and says when to use
# which (+309 B); the plan sentences say that views are captured again after every edit and stale ones are
# listed, that a request keeps twelve, and what region, image and frame mean, which a plan's schema cannot
# say (+410 B): 11,101 -> 11,820 B, measured. A model that read the old sentence stopped a turn early.
# Raised 11,830 -> 11,980 within toolset 39: one plan sentence says every step is validated before the first
# runs, so a program never sees what a script of the plan makes and shared materials belong in the program,
# before the script (+162 B: 11,811 -> 11,973, measured). Without it a plan of that shape lost a round of about
# 14 s (fast_tier_reliability.rst).
# Unchanged within toolset 39: the API-lookup sentence asks for a lookup only of an API the model is unsure of and
# says from_pydata needs none (+6 B: 11,973 -> 11,979, measured). Models otherwise looked up Mesh.from_pydata, which
# the instructions already state, before an arch script.
# Raised 11,980 -> 12,060, measured 11,979 -> 12,059 B (+80): one fact, since the host changed. "Exact host
# validation rejects plans before work" was no longer true of every plan: an invalid lookup or job start is refused
# alone, after the steps before it run (plan_validation; agent_integration.rst, "Operations the host refused
# alone"), so the sentence says so.
# Raised 12,060 -> 15,600 for the facts-only text, measured 12,059 -> 15,599 B (+3,540): the text states facts and
# constraints only. Claude's plan schema carries no tool descriptions, so a prescription that hid a tool fact became
# that fact; the kit's exact surface, the Blender 5.2 API facts, what each lookup tool answers and the plan
# mechanics the host enforces are stated.
# Raised 15,600 -> 15,610, measured 15,599 -> 15,609 B (+10): the view text names the free camera among views and
# drops "1-3", since six reference pairs fit a call (performance.rst, "Free cameras"), in this text's wording (what
# the call takes, no advice).
# Raised 15,610 -> 15,664, measured 15,663 B on the merged tree (integration, 2026-11-28): toolset 63's Folder as context
# sentence (+101 B, agent_chat.rst) joined with toolset 62's bake pieces; no text of its own.
# Raised 15,664 -> 15,922, measured 15,921 B on the merged tree (ai-motion-220): the job reference's MOTION line and
# BAKE_MAPS' targets and pack_files in its kind line (+258 B; the MOTION line was measured on v5 as +152 and +108).
# Integration restamp (candidate L 12-01): measured 16,136 B on the merged tree = ai-motion's 15,921 + gap-bake's +215
# (light_maps and node_maps in angelo_job_start's arguments); both in BUDGET-LEDGER-2.2.0.md.
# v2.4.0 opt-r2 lossless instruction prose tightening (measured 12,903 B + parallel ON <= 13,550 B).
# v3.0.0 integrated (measured 13,175 B OFF / 13,700 B ON incl. 525 B lead announcement; still -2,436 B below v2.2.0's 16,136 B).
# v3.3.0 native-first guidance + angelo.run() shim (measured 13,378 B OFF / 13,903 B ON incl. 525 B lead announcement; still -2,233 B below v2.2.0's 16,136 B).
# v4.0.0 Agent Discovery (Unreal 5.9 ANGELO_UNREAL + BUILTIN_STUDIO_SUMMARY + FEATURES): measured 14,618 B OFF / 15,143 B ON (still -993 B below v2.2.0's 16,136 B).
CLAUDE_INSTRUCTION_BUDGET_BYTES = 15250
# Every tool declared in full, as voice and external Codex threads declare them.
# Raised 100,000 -> 101,200 with toolset 37: angelo_view's description states what each picture
# shows, costs and leaves out (+1,632 B) and its schema gains region, image and frame (+256 B):
# 99,205 -> 101,095 B, measured (agent_integration.rst, "Toolset 37"). Voice and external Codex
# threads declare every tool in full; an OpenAI thread defers and sends 71,506 B.
# Raised 101,200 -> 102,000 with toolset 38: angelo_job_start's production fields (sources, cage,
# extrusion, ray_distance, image and one sentence: +628 B) and angelo_view's file, with what it shows
# of a job's outputs (+212 B), took them 101,095 -> 101,935 B, measured (agent_integration.rst,
# "Toolset 38"). The job tools are deferred everywhere else; an OpenAI thread sends 72,282 B.
# Unchanged with toolset 39: angelo_view's declaration states its new pictures (+1,440 B): 98,675 -> 100,115 B,
# measured (agent_integration.rst, "Toolset 39").
# Raised 102,000 -> 102,200 within toolset 40, measured 101,556 -> 102,167 B (+611): angelo_view's free cameras and
# reference pairs (performance.rst, "Free cameras").
# Raised 102,200 -> 102,560 within toolset 40, measured 102,167 -> 102,550 B (+383): a reference pair's compare and
# the MATCAP, CURVATURE and DEPTH looks (performance.rst, "Reference comparisons").
# Raised 102,560 -> 102,850, measured 102,550 -> 102,841 B: the animated read-back (+291 B).
# Raised 102,850 -> 105,240, measured 102,841 -> 105,235 B: function-calling connections declare every tool, the
# three web export tools included (+2,191 B; code mode defers them, doc/angelo/web_export.rst, toolset 42), and
# angelo_job_start's format SCENE and an animation's frame-pattern name with its pattern (+203 B, VFX audit A2; one
# enum item, not one per format, because every turn carries the schema).
# Unchanged with toolset 43: voice, app and external threads are never offered the angelo_workers_* family, so every
# tool declared in full is 105,235 B with parallel edit ON as shipped and OFF alike (measured).
# Raised 105,240 -> 105,640, measured 105,235 -> 105,630 B (+395): angelo_job_start states each kind's fields from
# the table its validator reads (job_spec.fields_by_kind), so its flat schema no longer offers a field the host
# refuses for that kind (a Sol still render named with an animation's name cost a correction round, 2026-10-29).
# Raised 105,640 -> 106,000, measured 105,630 -> 105,978 B (+348): angelo_studio_generate's video kind (fal, 1.0.8):
# its duration and audio options, one frames array and one sentence; resolution became a bounded string the host
# checks per model instead of an enum of every model's values (generative_studio.rst, "Video").
# Raised 106,000 -> 106,320, measured 105,984 -> 106,295 B (+311): BAKE_MAPS joins angelo_job_start
# (bake every PBR map at once; long_jobs.rst, "Texture sets"), declared with only its kind, packing and material; the
# Bake Maps card's other choices are person-only fields no agent is offered (bake_maps_spec.CARD_FIELDS).
# Raised 106,320 -> 106,580, measured 106,295 -> 106,558 B (+263): angelo_job_start's RENDER_REGION
# kind and its region (doc/angelo/render_region.rst): a region of the last render rendered again in Blender's Render
# Result.
# Raised 106,580 -> 106,690 (maintainer ruling, 2026-10-31), measured 106,558 -> 106,668 B (+110,
# about 57 tokens, cached): angelo_view's UV_CHECKER shading and its one clause (uv_checker.rst).
# Raised 106,690 -> 106,800 with toolset 46 (1.0.8), measured 106,668 -> 106,786 B (+118): angelo_agent_capabilities'
# FEATURES family and its clause. angelo_app_feature itself is never declared in full there (tool_specs.dynamic_tools):
# +0.7 KB per voice request for a rare spoken request the + menu row serves.
# Raised 106,800 -> 107,000, measured 106,790 -> 106,964 B (+174): angelo_web_check/angelo_web_export's
# baked_materials and one sentence on the export (a current BAKE_MAPS material exports with it; long_jobs.rst, "Baked
# materials at export"). The web tools are deferred: a turn that never exports for the web sends only their names.
# Raised 106,800 -> 108,450 with toolset 49 (1.0.9), measured 106,790 -> 108,426 B (+1,636, cached): the engine
# preflight's two tools in full, as voice threads declare the web export's. Without them a spoken "is this ready for
# Unity" had no read of the engine contracts and a fix had no typed path.
# Raised 108,450 -> 108,504 (1.0.9 audit), measured 108,426 -> 108,480 B (+54, cached): angelo_engine_check's code
# argument, the details fetch its grouped findings point to; each result then carries a few examples per rule, not
# every finding (doc/angelo/engine_preflight.rst, "Tool results").
# Together on 1.0.9's merged tree, measured 108,654 B: the 108,480 above plus the baked_materials +174 above, which
# reached this budget separately.
# Raised 108,660 -> 108,740 with toolset 55 (2.0.0), measured 108,654 -> 108,726 B (+72, cached; 56,297 -> 56,335
# tokens): angelo_execute_python's sentence stating a script's length limit (script_store.LIMIT_SENTENCE). Without
# it an agent met the limit only as a refusal after writing the whole script: one wasted script of over 32,768
# characters and a round (agent_integration.rst, "Toolset 55"). The Claude plan schema is unchanged (57,246 B).
# Raised 108,740 -> 108,940 (2.1.0), measured 108,726 -> 108,927 B (+201, cached): BAKE_MAPS's for_engine and
# for_link in the job tool's schema and description (long_jobs.rst, "Texture sets"): a texture set baked with the
# packing an engine's own material editor, or an Angelo engine link, reads. MODEL-FACING: a coordinator's gate
# decides it (toolset bump at merge).
# Raised 108,940 -> 109,210 with toolset 57 (2.1.0), measured 108,927 -> 109,194 B (+267, cached; 56,439 -> 56,577
# tokens): angelo_job_start's RETOPOLOGY kind, its faces and symmetry (eight mirror-axis values, as an enum like
# sculpt's) and one 83 B sentence (retopology.rst). A first draft's sentence was 300 B; what the receipt reports
# reaches the agent with the receipt. Without the kind, clean quads were a script of QuadriFlow, which refused or
# failed on 20 of the 42 held-out benchmark runs (agent_integration.rst, "Toolset 57"). MODEL-FACING: a
# coordinator's gate decides it.
# Raised 109,210 -> 109,750 with toolset 58 (2.1.0), measured on the merged tree 109,194 -> 109,740 B (+546, cached;
# 56,577 -> 56,860 tokens; coverage_prefix.py, OFF and --parallel-on alike): angelo_job_start's UV_LAYOUT kind and its
# layout, the uv_layout operation's parameters by name and type or enum (uv_layout.rst). Typed, a wrong key is refused
# by the schema check before a round is spent (agent_integration.rst, "Toolset 58"). MODEL-FACING: approved by the
# coordinator as a new capability, set from the merged tree's measurement.
# Raised 109,750 -> 110,394 with toolset 62 (2.2.0, renumbered at integration), measured 109,740 -> 110,384 B (+644,
# cached): BAKE_MAPS's pairs (several high-to-low pieces in one job; its handles typed as object handles, +189 of it,
# so short handles in a pair resolve like target's), atlas (one texture set for several objects),
# mesh_maps (material ID, curvature, thickness, object-space normal) and pack_files (custom packed files, one string
# each), with no sentence of their own: the feature lookup
# explains them (long_jobs.rst). Capabilities the agent had no other way to get; one job of pairs instead of a job per
# piece: one approval instead of N and 8% less job time (benchmark_bake_pairs.py). Orchestrator ruling 2.2.0 (A),
# BUDGET-LEDGER-2.2.0.md.
# Then 110,394 -> 110,495, measured 110,384 -> 110,485 (+101): a pair's target, sources and cage are pointers, each the
# handle or {"object": handle} (action_schema_types.POINTER; test_native_schema_consistency), as read-backs show them;
# a model that wrote one wrapped was refused.
# Then 110,495 -> 110,638, measured 110,485 -> 110,628 (+143): BAKE_MAPS's targets, declared to the agent for one
# texture set of objects baked from their own surfaces (with atlas; 2.2.0 bake review, S4: the card could, the agent
# could not, the parity floor).
# Then 110,638 -> 110,654, measured 110,628 -> 110,644 (+16): a pair's objects are action_schema_types.POINTER itself,
# which takes a $alias and either handle length too (test_native_schema_consistency: one way to name an object).
# Raised 109,750 -> 110,460 with 2.2.0's MOTION kind (ai-motion-220), measured on release/v2.2.0 01b62ca3e1b
# 109,740 -> 110,451 B (+711): angelo_job_start's MOTION kind (motion from words onto a character: segments, path,
# reach, root_motion, seed) and one sentence, trimmed from +1,075 B (bounds and handle patterns are validated by
# job_motion_spec, not declared). Without it the agent has no way to generate motion at all. Logged in the 2.2.0
# budget ledger; the integrator restamps the merged total.
# Raised 110,460 -> 110,832 with MOTION's poses and between (ai-motion-220), measured 110,451 -> 110,823 B (+372) after
# trimming the description by 114 B (the receipt's check names and pose kinds, which the receipt and the schema's enum
# already say): a character's own poses held at frames, and in-betweens between two keyed poses, which the agent can't
# otherwise ask for. The per-kind fields line now lists both (2.2.0 break-it S10). Logged in the 2.2.0 budget ledger.
# Merged with release 2.2.0 (b6edc4dae33, 110,654 for 110,644 B): 111,746 B measured on the merged tree (+1,102: MOTION's
# fields as above, +1,083, and BAKE_MAPS' targets and pack_files named in its per-kind line, +19, which it took but
# the line never stated: test_native_tool_kind_fields). Logged in the 2.2.0 budget ledger.
# Lowered 111,756 -> 111,721: MOTION's description trimmed by 35 B (segment and reach shapes the schema already
# gives), measured 111,711 B. Logged in the 2.2.0 budget ledger.
# Then 110,654 -> 110,675, measured 110,644 -> 110,665 (+21; toolset 65, fbx fixes, renumbered at integration):
# angelo_engine_fix's code enum gains clip_outside_range, the one-take FBX profile's cut clip (fbx_io.rst, "The engine
# preflight"). The 21 B are the enum value itself, nothing to trim; without it the finding's typed fix
# (fit_scene_range) is offered to the agent but its call is refused by the schema. The Claude plan schema is unchanged.
# Then 110,675 -> 111,428, measured 110,665 -> 111,418 (+753; toolset 66, native-fbx, renumbered at integration;
# coverage_prefix.py --parallel-on): angelo_engine_export declared in full for Codex, its description trimmed to what
# changes a call (engine_export.rst, "Agent"). MODEL-FACING: the coordinator's gate decides it (BUDGET-LEDGER-2.2.0.md).
# Toolset 66 export target enum drops the six compact JSON bytes for "WEB" and its comma. Applying that delta
# to coverage_prefix.encoded()'s recorded result gives 111,418 -> 111,412 B, with the same 10 B headroom.
# Then 111,422 -> 111,325, measured 111,412 -> 111,315 (-97; integrator's budget rule, 2026-11-30): the export's
# description says only what changes a call (the preset, output and its default, free names, read-back, findings
# grouped as angelo_engine_check's). Toolset 66's net over the base: +671 (110,644 -> 111,315); BUDGET-LEDGER-2.2.0.md.
# Integration restamp (integrator-220, candidate L 12-01): merged tree 113,160 B = base 110,644 + native-fbx +671 +
# ai-motion +1,048 + the BAKE_MAPS per-kind line +19 + gap-bake +778 (light_maps/node_maps +659, pass rules +8 and +111);
# every line approved in BUDGET-LEDGER-2.2.0.md.
# Raised 113,170 -> 114,640 with toolset 67 (v2.3.0 integrated F5final17 + Wave 2 + 2.5, measured 114,622 B):
# semantic face selector fields, PIPE primitive, 4 deferred modeling kinds + 2 spatial checks, 6 deferred anime kinds,
# hand_grab_prop + angelo_rig_hand_grab, and 3 shape key kinds + shape_key_audit in codex_arguments.
# Raised 114,640 -> 114,920 with v2.3.0 Wave 4 Top-8 + 6 Anime Character Pipeline deferred action names (measured 114,897 B).
# Wave 5 adds anim_layer (+13 B) and 3 wrapped kinds body_pose, root_motion_extract, rig_retarget (+49 B; wrapped_ops.rst).
# Then 115,000 -> 114,889, measured 114,968 -> 114,857 (-111; 2.3.0, coordinator's 2.2.0 L follow-up): BAKE_MAPS's
# declaration keeps only what the schema cannot say about light_maps passes; the finer pass rules are refused with
# their fix by check_light (long_jobs.rst, "Lighting maps"), never a wrong map. The same 32 B headroom.
# v2.4.0 integrated 103 kinds (Track 1 Stylized Hair + Track 2 Clothing Refit + Track 8 schema compaction):
# measured 99,683 B (-15,174 B / -13.2% vs R13e's 114,857 B despite +7 new action kinds).
# v2.4.0 opt-r2: factor_object_oneof + lossless tool description tightening: measured 92,024 B (-7,659 B); ratchet budget down.
# v2.4.0 audit fix (L8-08..L8-13): restore safety & behavioral qualifiers on angelo_execute_python, angelo_view,
# angelo_job_start, angelo_rig_hand_inspect, angelo_flow_run, angelo_sculpt_batch, angelo_scene_object/delta,
# angelo_memory_update, and angelo_goal: measured 92,514 B (+490 B, still -7,169 B vs pre-R2).
# v2.4.0 Track 4 (learn-viewport-guide): deferred read-only angelo_coach_guide tool (SHOW/CLEAR/HAIR_PRESET/
# MEASURE_FIT, 3D reference curves/ribbons/arrows/rings/boxes/spheres/points, step progress & shortcut HUD):
# measured 93,856 B (+1,342 B; still -21,001 B / -18.3% below v2.3.0's 114,857 B; lean plan +21 B = 2,685 B OFF / 2,755 B ON).
# v2.5.0 integrated (+25 deferred action kind names -> 128 total kinds):
# measured 94,401 B (+545 B; still -20,456 B / -17.8% below v2.3.0's 114,857 B; lean plan unchanged at 2,685 B OFF / 2,755 B ON).
# v3.0.0 integrated (+72 deferred action kind names -> 203 total kinds):
# measured 95,433 B (+1,032 B; still -19,424 B / -16.9% below v2.3.0's 114,857 B; lean plan unchanged at 2,685 B OFF / 2,755 B ON).
# v3.2.0 Pillar 1 (+post and +rollback on angelo_scene_program & angelo_execute_python):
# measured 95,543 B (+110 B; still -19,314 B / -16.8% below v2.3.0's 114,857 B; lean plan unchanged).
# v3.3.0 (toolset 71: +angelo_query, +angelo_measure, +angelo_action_catalog_search in dynamic_tools):
# measured 102,280 B (still -12,577 B below v2.3.0's 114,857 B; compact MCP mode is <= 15 KB).
# v4.0.0 Wave 1+2 (+17 studio actions -> 284 total) + Agent Discovery (scope='FEATURE'): measured 104,965 B (still -9,892 B below v2.3.0).
# v4.0.0 toolset 87 (318 total actions across all v4.0.0 studios): measured 105,821 B (still -9,036 B below v2.3.0's 114,857 B).
DECLARED_TOOLS_BUDGET_BYTES = 106000
