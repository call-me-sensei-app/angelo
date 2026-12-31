# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which Angelo sources are scanned, and how.

``UI_MODULES`` draw or build interface text: every human-readable literal in
them must be wrapped (``n_``/``iface_``/``tip_``/``rpt_``/``plural_``/``notice``),
be a Blender-native literal (``text=``, ``bl_label``, property ``name=``), or
carry an inline ``# i18n: <reason>`` for text a user never reads translated
(model-facing wording, log lines, protocol constants). Every other module is
checked for chat notices and built native text only.

A new add-on module that looks like UI (it draws, defines operators or panels,
or already marks strings) must be classified here: the host test fails until it
is added to ``UI_MODULES`` or ``NON_UI_MODULES`` with a reason.
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
STARTUP_FILES = ("scripts/startup/angelo_default_layout.py", "scripts/modules/_console_angelo.py",
                 "scripts/modules/_console_angelo_genai.py")
LOCALE_DIR = ROOT / "locale/angelo"
POT = LOCALE_DIR / "angelo.pot"

UI_MODULES = frozenset("""
headless_busy_card headless_window_busy headless_window_lock headless_window_relay
learn_card_draw learn_cards learn_chip learn_guide_presets learn_lessons_runner learn_lessons_spec learn_resolver learn_routes learn_routes_angelo_text learn_routes_v300 learn_rows learn_ui
takes_card takes_ui light_mixer_card light_mixer_ui animator_pack_card animator_pack_card_sections animator_pack_card_text animator_pack_ops animator_pack_ui animator_pack_ui_actions animator_pack_ui_tools body_jiggle_region_modal volume_array_card volume_array_ui shelves_migrator_card shelves_migrator_ui
animator_trails_draw animator_trails_ghost animator_sliders animator_pivot_xform animator_repath_offset animator_path_timing animator_selection_sets char_conform_card char_conform_ops char_conform_overlay char_conform_pin_modal char_conform_ui char_precision_card char_precision_extra_ops char_precision_ui cloth_fabric_ops cloth_multilayer_ops deformable_solver_ops deformable_solver_ui_ops rig_transfer_card rig_transfer_joints_draw rig_transfer_joints_modal rig_transfer_live rig_transfer_ops rig_transfer_refit rig_transfer_ui
garment_draw_panel garment_flat_retopo_ops garment_fold_draw garment_live_drape garment_pattern_ops garment_procedural_ops
garment_pattern_editor_draw garment_pattern_editor_input garment_pattern_editor_layout garment_pattern_editor_modal garment_pattern_graph_ops
garment_studio_card garment_studio_ops garment_studio_ui poly_flow_extrude puppet_pose_modal puppet_pose_ops
ref_board_overlay retopo_surface_draw tactile_hand_feel_modal wrinkle_maps_ops
blockout_video_card blockout_video_ui pbr_paint_card pbr_paint_ui pbr_brush_tool openpbr_card openpbr_ui image_to_pbr_card image_to_pbr_ui char_studio_card char_studio_ui fracture_damage_card fracture_damage_ui
hand_motion_card hand_motion_ui face_eye_card face_eye_ui hair_card_studio_card hair_card_studio_ui ref_sandbox_card ref_sandbox_ui
mograph_fields_card mograph_fields_ui pro_scene_card pro_scene_ui skin_voxel_card skin_voxel_transfer_tab skin_voxel_ui weight_inpaint_ops weight_inpaint_blender weight_inpaint_transaction
v27_physics_card v27_physics_ui jolt_physics_ui_ops v27_char_card v27_char_ui v30_fluids_card v30_fluids_ui
v30_pipeline_card v30_pipeline_ui game_dev_card game_dev_ui arch_cad_card arch_cad_ui studio_command_palette ui_kit_studio model_import_ui
rules_ui rules_sheet project_rules_host composer_mention_ui crash_resume_ui context_folder_ui context_folder_host
context_folder_write attachment_approvals one_file_checkpoint one_file_feedback
loops_menu view3d_angelo_menu chat_band_overflow
preview_preparing approval_disclosure dialog_disclosure media_disclosure flow_pick_ui chat_fast_confirm markup_disclosure
collision_fit splat_mesh
face_rig_card face_rig_card_live face_rig_confirm face_rig_controls face_rig_live face_rig_ops face_rig_ui
helpers_ui helpers_reports helper_wheel helper_wheel_draw helper_wheel_layout helper_wheel_spec
chat_picker_draw chat_reconnect chat_welcome_model composer_chips
markup_chrome markup_draw markup_edit markup_edit_host markup_layout markup_overlay markup_resize markup_send markup_ui lasso_target_select
fab_preferences fab_settings fab_ui fab_overlay fab_overlay_footer fab_overlay_notice worker_mirror_events
camera_preview_setting node_layout_setting node_editor_layout_ui agent_changes_forget strict_protection project_folder project_folder_ui
about_card card_tips game_physics game_physics_ui agent_workspace_ui approvals approval_review canvas_controls chat_composer chat_drop clipboard_image chat_popovers chat_settings chat_titles chat_view
chat_welcome checkpoint_images checkpoint_restore_ui checkpoint_seal connect_hero team_access
chat_selection chat_replies chat_notices chat_resend chat_pending turn_end call_ended review_again chat_start_states chat_toggle chat_hint chat_launcher asset_shelf_add media_shelf shelf_empty studio_toggle studio_video studio_video_ui studio_3d_price studio_media_tiles flow_video_node flow_open flow_window flow_start flow_menu studio_to_flow flow_text_field flow_setup asset_browser_entry asset_browser_states studio_workspaces chat_destinations
checkpoint_review_ui checkpoint_settings_ui console director director_select_through feedback_ui uv_checker uv_checker_card uv_inspect display_text editor_types first_run flow_approvals
flow_chat flow_drop flow_nodes flow_recipe_ui flow_ui intro key_store managed_policy preferences_ui preview_branding
project_brief_rebind_ui quick_connect opencode_ui acp_harness_ui acp_harness_ui_text saved_keys_ui shared_keys_ui settings_import_card settings_import_ui snapshot_blocks splash_setup setup_card start_card places_card places_store firstlaunch_controls studio studio_draw studio_input studio_ops studio_asset_ops studio_library_ops studio_provider_ui media_drop studio_item_menu media_menus studio_approvals magnific_ops magnific_run
studio_chat team_account_ui team_offline connection_access policy_notes team_chat team_connections team_errors team_library_approvals team_pages
team_status_bar team_token_store mcp_sessions ui voice_ui welcome_screen welcome_slides welcome_art flow_character_nodes flow_character_ui studio_workflow_ops studio_workflows
app_notices card_draw card_host card_host_input card_host_query card_scene card_kit card_kit_header card_kit_rows card_kit_section crash_card crash_ui update_card update_card_addons update_restart update_restart_save_as update_ui updates_prefs whatsnew_card
grant_hints approval_steps chat_card_draw chat_cards detail_keys review_card review_text job_approvals job_chat job_desktop job_ui trusted_scripts_ui recovery_review
uv_layout_ui uv_layout_refusals pixel_art_ui pixel_art_export pixel_art_card pixel_art_paint pixel_art_cursor
activity_text plan_notice chat_history chat_rows chat_rows_details chat_rows_under step_reports step_rows step_details live_progress edit_tool_hold edit_tool_status live_row chat_guard chat_blocks changes_popup approval_wait launcher_waiting auto_reasons
stop_notice share_refusal_notice stopped_request chat_workspace_notice
ui_kit ui_kit_builder ui_kit_controls ui_kit_field ui_kit_rows ui_kit_select ui_kit_status ui_formats activity_details draft_overflow chat_goal
planning_card planning_text planning_ui
chat_add_menu chat_add_nav chat_add_draw chosen_tools
library_actions library_overlay library_overlay_draw library_overlay_footer library_overlay_ghost library_ui library_approvals
web_export_ui web_preview session_page web_shader web_shader_ui engine_link_ui shot_capture shot_capture_ui engine_suggest_ui
app_feature_approvals engine_link_tool_approvals engine_fix_approvals download_approvals
chat_usage usage_view
providers_menu providers_page_draw providers_page_groups providers_page_host providers_page_model providers_page_team providers_sheet providers_page_rail connection_form
providers_page_actions
providers_page_external external_ui external_access app_policy external_setup_text third_party_mcp_ops
endpoint_check endpoint_connections endpoint_keys endpoint_routes endpoint_sheet endpoint_ui providers_page_endpoints
personal_endpoints personal_endpoint_ui personal_endpoint_sheet providers_page_personal endpoint_discovery endpoint_check_context endpoint_pin tool_text_notice endpoint_network_reason
session_rail session_rail_draw rail_minimized live_view_draw worker_approval worker_dispatch document_scene document_identity document_offer session_inherit session_inherit_ui
worker_consent_lead worker_mirror_cards worker_mirror_opens
photo_drop photo_drop_card photo_drop_choices photo_drop_jobs
render_engines ai_render ai_render_card engine_setup engine_status unreal_render_engine unreal_render_ui
bake_maps_card bake_maps_card_corner bake_maps_card_pack bake_maps_card_light bake_maps_card_output bake_maps_card_targets bake_maps_nodes
bake_maps_text
render_region render_region_card render_region_draw render_region_pills shape_cut_tool
bevel_edit_tool bevel_edit_card bevel_edit_logic bevel_edit_live bevel_edit_view detail_insert detail_insert_tool
decal_card decal_edit_ops decal_panel decal_picture_ops decal_spec decal_tool decal_ui
tension_map tension_map_card tension_map_logic retopology_ui anim_layers_ui
flesh flesh_card flesh_logic
scatter_ui scatter_card scatter_card_system scatter_text scatter_spec scatter_system scatter_rebuild
scatter_wind scatter_realize scatter_realize_checks scatter_restore scatter_paint scatter_paint_ui
foliage_ui foliage_ops foliage_props foliage_brush foliage_brush_draw foliage_spec foliage_system foliage_points foliage_stroke foliage_library foliage_gen_spec foliage_gen_build foliage_gen_ops
detail_ui detail_card detail_counts detail_pieces_ui detail_frame_life
look_ui look_card look_autofocus look_autofocus_bake look_autofocus_first_key
sky_ui sky_card sky_card_dates sky_card_weather light_ui light_card light_place_tool light_place_card
skeleton_report_card skeleton_check_ui skeleton_menu
engine_export_ui engine_export_card engine_export_menu
rigging_ops hand_grab_ops hand_grab_verdict hand_grab_card hand_grab_ui shape_key_ops shape_key_card shape_key_ui cloth_refit_ops cloth_refit_pipeline cloth_refit_card cloth_refit_ui ik_controls rig_edit rig_auto_markers rig_auto_draw rig_auto_receipt rig_auto_hands rig_auto_session
anime_card anime_card_ops anime_ui
hair_card hair_card_sections hair_panel_workflow_ops hair_ui hair_sculpt_draw hair_sculpt_ops hair_sculpt_tool hair_texture_tool hair_texture_ui
rig_auto_skin rig_twist_ui rig_twist_read
motion_card motion_card_actions motion_card_checks motion_card_extras motion_card_local motion_text motion_between_card motion_between_text
motion_combo_card motion_combo_checks_ui motion_combo_ops motion_combo_prompt_ui motion_combo_text motion_combo_preview motion_prompt_ops
version_carry_over_ui safe_start_notice carry_over_finish addon_server_notice third_party_mcp_notice
conversations conversation_scope conversations_delete conversations_layout conversations_popover conversations_ui message_time model_picker_ui
agent_target_labels surface_focus

checkpoint_store_text refused_saves moved_state_notice restored_document viewport_hud
diagnostics_panel_ui extra_exports_ui jewelry_card jewelry_card_spec jewelry_ui jewelry_ui_actions
realtime_fur_ui surface_effects_ui vrm_panels vrm_sandbox_ops vrm_ui
server_offload_ui server_offload_panel providers_page_compute rna_guard_prefs scene_qa_ui chat_rows_v320
agent_macro_card agent_macro_ui component_packs_ui blend_compact_ui
animator_pack_card_pivots animator_pivot_ops external_pairing_ui hair_turnaround_ops image_to_pbr_card_tabs
studios/procedural_motion/card_section studios/cine_camera/card_section
studios/yarn_tailoring/card_section studios/yarn_tailoring/spec studios/yarn_tailoring/yarn_weave_blender studios/yarn_tailoring/cloth_sweep
studios/parametric_character/card_section studios/parametric_character/spec studios/parametric_character/ops
garment_tailor_seam_modal studios/airflow/card_section studios/airflow/spec
studios/tailor/card_section studios/tailor/spec studios/ipc_refine/spec
studios/sim_pipeline/spec studios/sim_pipeline/node_tree
studios/anyhair/card_section studios/anyhair/operators
animator_limb_hud animator_pivot_bank_modal garment_sewing_section
hair_sculpt_tool_modal hair_strand_gizmo learn_viewport_guide
""".split())

# Modules whose text a model reads (tool specs, schemas, guidance, observations, prompts). They never translate:
# the host test forbids ui_text there, and the extractor skips them (their literals are not interface text).
MODEL_FACING = frozenset("""
tool_specs plan_schema agent_guidance tool_content schema_compaction strict_schema action_schemas action_catalog
scene_spec validation_spec program_spec memory_spec sculpt_spec view_spec studio_spec flow_spec anim_spec
node_edit_spec team_library_spec execution_spec identifiers blender_tools model_profiles model_routing turn_context
context_ledger context_rebase memory_context job_spec job_store job_start_wait
read_spec data_path data_read data_read_rows data_read_values data_read_policy
blend_file blend_file_listing blend_file_paths
external_mcp_tools
worker_spec visibility_facts
library_spec library_agent blender_assets_agent blender_asset_previews char_conform_spec rig_transfer_spec foliage_program garment_pattern_graph_spec
hand_motion_spec face_eye_spec char_pose_spec char_portrait_spec char_lod_spec gltf_conformance_spec
hair_card_studio_spec hair_card_studio_presets ref_sandbox_spec
""".split())

# Modules with UI-looking code that never shows translatable chrome, and why.
NON_UI_MODULES = {
    "document_continuity": "cross-platform document continuity matching, Angelo save ledger, and native autosave recovery bridge (no drawing, no UI text)",
    "action_node_graphs": "typed shader/geometry node-graph construction and preview metadata for scene programs (no drawing, no UI text)",
    "action_nodes": "private Principled/shader material assignment and Geometry Nodes scene-program kernels (no drawing, no UI text)",
    "action_pbr_ops": "native Blender 5.3 staged scene-program kernel for material_pbr_preset (no drawing; n_ labels translated by callers)",
    "action_world": "staged world_configure scene-program kernel on private stage scene World copy (no drawing, no UI text)",
    "blender_tools": "model-facing main-thread Blender tool dispatcher (MODEL_FACING; no UI chrome)",
    "feature_guide_v410": "model-facing v4.1.0 feature guide catalog entries (no drawing, no UI text)",
    "ipc_physics_bridge": "cross-platform ctypes bridge to Angelo's native Exact IPC physics library (no drawing; n_ messages translated by UI callers)",
    "ipc_physics_materials": "SI textile, volumetric soft-body, pneumatic inflatable and Cosserat hair material presets (no drawing; n_ labels translated by UI callers)",
    "materialx_io": "pure-Python MaterialX v1.39 OpenPBR Surface XML serializer, parser and BSDF builder (no drawing; n_ messages translated by UI callers)",
    "matsynth_pbr": "Blender shader graph builders for native infinite-resolution procedural PBR nodes (no drawing; n_ labels translated by UI callers)",
    "v330_domain_nodes_scene_ops": "scene-program domain execution kernels for nodes, shading, images, physics and scene hygiene (no drawing, no UI text)",
    "session_inherit_payload": "audience-safe, redacted, priority-budgeted model-facing handoff JSON builder for session_inherit (no drawing, no UI text)",
    "session_inherit_paths": "strictly O(N) zero-allowlist path/URI scrubbers factored out of session_inherit_payload (no drawing, no UI text)",
    "program_objects": "stages native program kernels (no drawing): its refusals are n_ constants raised as English "
                       "ProgramError text, translated where the chat shows a tool's error (display_text.shown)",
    "component_packs_spec": "optional component pack path/locale/install specification (no drawing, no UI chrome)",
    "component_packs_manifest": "optional component pack Ed25519 manifest verifier and URL policy (no drawing)",
    "component_packs_archive": "optional component pack zip extraction and transactional swap helpers (no drawing)",
    "component_packs_download": "background downloader and receipt manager for optional component packs (no drawing)",
    "voice_backends": "cross-platform audio capture/playback adapters (no drawing; voice_ui renders translated UI)",
    "voice_dictation_engines": "cross-platform on-device dictation runners (no drawing; voice_ui renders translated UI)",
    "mocap_backends": "cross-platform facial/body MoCap backend catalog and wire decoders (no drawing)",
    "mocap_retarget": "3D coordinate-space retargeting math and LZ4 packet unwrap for MoCap streams (no drawing)",
    "face_webcam_runners": "background webcam capture loops for MediaPipe Tasks and OpenSeeFace (no drawing)",
    "system_readiness": "read-only structured readiness snapshot for coding agents, CLI, and diagnostics (no drawing)",
    "mograph_fields_gizmo": "draws 3D wireframe field gizmo spheres/axes in the viewport (GPU geometry only, no text)",
    "playback_cache_live": "draws colored cached-frame timeline strips via GPU shader (no UI text)",
    "shader_node_previews": "draws GPU thumbnail previews above shader nodes (no UI text)",
    "program_preimages": "binds and seals native settings storage (no drawing): its refusals are n_ templates raised "
                         "as display_text.Text, translated where the chat shows a tool's error",
    "program_undo": "settles native settings Undo (no drawing): its refusals and the restore-check error are n_ "
                    "constants, translated where the chat shows a tool's error (display_text.shown)",
    "chat_workspace": "each chat's own folder and the move of the shared one (no drawing, no text shown): the card "
                      "that says where the files went is chat_workspace_notice's",
    "learn_option": "per-chat Learn/Coach mode persistence in learn.json (no drawing, no user-facing text shown; "
                    "learn_ui and learn_chip draw all translated controls and notices)",
    "window_tips": "hands a canvas control's tooltip to the window's own (wm_tooltip.cc): breaks the text its callers "
                   "already translated into rows and requests it; it draws nothing and has no text of its own",
    "welcome_fit": "the welcomes' horizontal fit: measures and wraps text its callers give it (text_layout); it draws "
                   "nothing and has no text of its own",
    "disclosure_gate": "the rule for commit actions: wraps and measures a surface's own text (blf) and records what "
                       "was drawn; it draws nothing and has no text of its own",
    "providers_menu_input": "the AI Providers page's open menu as an input owner: routes events, draws nothing, no text",
    "decal_collection": "which collection a new decal goes into (no drawing, no text)",
    "decal_cache": "runtime surface/chart caches and mesh attribute/deform helpers for decals (no drawing, no text)",
    "decal_material_controls": "shader node builders for per-decal facing fade, roughness and normal strength (no drawing, no text)",
    "decal_tool_draw": "GPU viewport hover preview mesh and outline renderer for decal_tool (no UI text)",
    "decal_unfold": "pure-NumPy isometric surface unfolding kernel for Conform decals (no drawing, no text)",
    "decal_unfold_adj": "oriented manifold half-edge adjacency and local subset builder for Conform decals (no drawing, no text)",
    "decal_unfold_relax": "vectorized 2D Procrustes chart relaxation and reframing for Conform decals (no drawing, no text)",
    "look_nodes_2_1": "Angelo 2.1.0's frozen Camera Look node builder, for recognising a look 2.1.0 saved (no drawing, "
                      "no text): bl_label is a node property name its comparison skips",
    "light_owner": "whether Light Rig may replace a role's light (no drawing): its refusals are n_ constants "
                   "light_ui translates where it reports them (shown); str(error) is English",
    "light_system": "the Lights card's model (no drawing): its refusals are English for the agent, a refusal with an "
                    "n_ template (KEYED_STRENGTH) shown translated by light_card",
    "hand_prop_settle": "finger-to-prop grab's opening room, exact-depth settling and verdict (no interface text)",
    "hair_panel_workflow_math": "pure-Python math for soft-falloff panel shaping, marker UV strands, sketch plans, head proxy patch matching, and procedural sub-assembly curves (no UI text)",
    "action_signature_card_data": "model-facing static action signature tables factored out of action_signature_card (no drawing, no UI text)",
    "hand_prop_pose": "finger-to-prop collision solver (no drawing, no interface text); solver.report() returns a "
                      "diagnostic dict",
    "hair_profile_editor": "floating 2D cross-section canvas for Stylized Hair: operator labels are Blender-translated "
                           "class text and GPU overlays draw technical geometry captions only",
    "hair_sculpt_artist_ops": "Blender operators for mirror/scissors/branch/extras/crown hair edits: operator labels and "
                              "descriptions are Blender class text; reports are short English status messages",
    "hair_sculpt_camera_trace": "camera-ray hair tracing and 2-view depth fit operators: model/script geometry engine "
                                "with Blender class text labels only",
    "hair_sculpt_curve_ops": "guide-curve anchor brush, edges-to-curves, and fill-gap operators: Blender class text "
                             "labels and short English operator status reports",
    "hair_sculpt_inspect": "non-destructive hair topology/normal/layer GPU inspect overlay: draws numeric mesh metrics "
                           "and technical telemetry; operator label is Blender class text",
    "hair_sculpt_mesh_brush": "island-masked mesh hair brush operator (Curve Brush, Relax, Shape Grab, Surface Snap): "
                              "Blender class text labels and short English operator reports",
    "hair_sculpt_modal_helpers": "viewport raycast/brush math helpers for the hair draw tool; no user-facing chrome",
    "hair_sculpt_spec_refs": "model-facing hair spec presets, hard-gate evaluator, and NB3 clump-map prompts (English "
                             "only, never translated)",
    "rig_pose_write": "writes bone poses and keys (no drawing, no text); its Layout class only reads like a UI "
                      "layout",
    "motion_control_transfer": "writes a control rig's keys (no drawing, no text); its Layout use only reads like a "
                               "UI layout",
    "motion_ggml": "GGML (kimodo.cpp) bundle verification and SHA-256 local pack import (no drawing, no UI text)",
    "motion_job_ext": "MotionRunner engine routing and captured start/end pose constraint helpers (no drawing, no UI text)",
    "motion_prompt_timeline": "pure-Python incremental prompt timeline slots, caching and reflow (no drawing, no UI text)",
    "motion_preview_rig": "zero-rig SOMA preview mannequin builder and retarget/foot-plant transfer (no drawing, no UI text)",
    "motion_studio_v330_spec": "model-facing scene-program schemas for motion_prompt_timeline, motion_preview_mannequin and motion_backend_inspect",
    "motion_studio_v330_ops": "scene-program execution kernels for motion_prompt_timeline, motion_preview_mannequin and motion_backend_inspect (no drawing)",
    "groom_abc_export": "UE5 Groom v1.5 Alembic (.abc) extractor and export operator (no drawing): operator label/props are Blender RNA class text",
    "char_pose_ops": "character support-plane contact lock, pose transfer, overlap audit, and CSV export operators (no drawing): operator labels are Blender RNA class text",
    "hand_motion_ops": "Handcraft hand motion library scene-program kernel (no drawing, no UI text)",
    "face_eye_anim": "Live Eye Motion F-curve, Slotted Action and constraint helpers (no drawing, no UI text)",
    "face_eye_ops": "Live Eye Motion, Gaze and Auto-Blink scene-program kernel (no drawing, no UI text)",
    "char_portrait_ops": "Portrait Skin & Iris PBR projection scene-program kernel (no drawing, no UI text)",
    "char_lod_ops": "Morph-preserving Character LOD0-LOD3 scene-program kernel (no drawing, no UI text)",
    "mesh_to_hair_v2_ops": "Mesh-to-Hair v2 UV lookahead extractor and UE5/dermis materializer helper (no drawing)",
    "v330_character_commit": "journaled commit and rollback hooks for v3.3.0 Character Pillars 14-17 (no drawing)",
    "hair_card_build": "Hair Card Studio Blender mesh/child builder and journaled v3.3.0 commit hooks (no drawing, no UI text)",
    "hair_card_studio_ops": "Hair Card Studio staged/live scene-program kernels (no drawing, no UI text)",
    "hair_card_shader": "Hair Card Studio packed atlas images and dual-lobe glTF 2.0 material builder (no drawing, no UI text)",
    "hair_card_studio_view": "Hair Card Studio viewport display switcher and diagnostic triptych renderer (no drawing, no UI text)",
    "ref_sandbox_build": "Reference Studio procedural rigged mannequin, hand, and quick garment builder (no drawing, no UI text)",
    "ref_sandbox_look": "Reference Studio Notan/Line Art shading, lighting presets, and camera capture (no drawing, no UI text)",
    "ref_sandbox_ops": "Reference Studio staged/live pose-coupled drape and hand posing kernels (no drawing, no UI text)",
    "ref_mannequin_math": "Pure-NumPy studio mannequin mesh/skeleton and macro cloth physics math (no drawing, no UI text)",
    "ref_hand_math": "Pure-NumPy procedural Realistic/BJD/Planar reference hand mesh and preset math (no drawing, no UI text)",
    "ref_sandbox_presets": "Pure-Python Reference Studio hand/body/garment preset tables (no drawing): human-readable labels are n_ constants translated by ref_sandbox_card",
    "hair_hm_ops": "Blender operators and dynamic HM cel shader / 3D light gizmo controllers (no drawing): operator labels/props are Blender RNA class text",
    "hair_refit_ops": "Blender operators for Hair Head-Refit and customization shape keys (no drawing): operator labels/props are Blender RNA class text",
    "hair_rig_ops": "Blender operators for Hair Physics Auto-Rig and live sway preview (no drawing): operator labels/props are Blender RNA class text",
    "hair_strip_uv_ops": "Blender operators for Hair Strip UV Rectifier, Flow Checker, and Optimizer (no drawing): operator labels/props are Blender RNA class text",
    "hair_texture_v2_ops": "Blender operators and shader adapters for Hair Texture v2 Studio (no drawing): operator labels/props are Blender RNA class text",
    "hair_vrchat_ops": "Blender operator for VRChat Hair FBX and Unity companion export (no drawing): operator labels/props are Blender RNA class text and reports use rpt_",
    "query_tool_ops": "Read-only Blender main-thread executor for angelo_query (no drawing, no UI text)",
    "v330_tools_registry": "Model-facing Tier-0 query, measurement, and action-catalog registry (no drawing, no UI text)",
    "garment_live_drape_controls": "LiveDrapeSession collider refresh, wind, macro fabric, unbuttoning and Shape Key helpers (no drawing)",
    "gemini_subscription": "the Gemini subscription's gate and its n_ messages: refusals carry their recipe "
                           "(notice) and statuses are display_text.Text, translated where the chat or AI Providers "
                           "shows them",
    "api_connections": "BYOK connection checks (no drawing): plan entitlement refusal is display_text.Text translated "
                       "where AI Providers shows it; transport/probe errors stay English",
    "authentication": "Native runtime and provider MCP sign-in/status worker (no drawing): MCP status is an n_ template "
                      "in display_text.Text translated where AI Providers shows it; CLI output stays English",
    "credential_binding": "credential destination binding (no drawing): key refusals are display_text.Text translated "
                          "where the connection sheet shows them; internal restore errors stay English",
    "model_routes": "GenAI billing-route mapping (no drawing): route_label translates direct/Team for the Media Studio "
                    "picker while catalog_metadata and model validation errors stay English",
    "alibaba_models": "Alibaba Cloud Model Studio video request builder and workspace-host validation (no drawing): "
                      "refusal and validation strings are n_ templates translated where Studio or the sheet shows them",
    "alibaba_video": "Alibaba Cloud Model Studio async video worker (no drawing): status/error strings are n_ templates "
                     "translated where Media Studio renders job cards and notices",
    "higgsfield_models": "Higgsfield video and Soul image request builder (no drawing): refusal and validation strings "
                         "are n_ templates translated where Studio renders notices",
    "higgsfield_media": "Higgsfield async video/image worker (no drawing): status/error strings are n_ templates "
                        "translated where Media Studio renders job cards and notices",
    "kling_models": "Kling AI direct video request builder (no drawing): refusal and validation strings are n_ "
                    "templates translated where Studio renders notices",
    "kling_video": "Kling AI direct async video worker (no drawing): status/error strings are n_ templates "
                   "translated where Media Studio renders job cards and notices",
    "scenario_models": "Scenario custom LoRA request builder and Basic auth validation (no drawing): refusal strings "
                       "are n_ templates translated where Studio or the sheet shows them",
    "scenario_media": "Scenario async image worker, LoRA discovery, and dry-run CU check (no drawing): status/error "
                      "strings are n_ templates translated where Media Studio renders job cards and notices",
    "magnific_models": "Magnific / Freepik upscaler, relight and style transfer request builder (no drawing): refusal "
                       "strings are n_ templates translated where Studio renders notices",
    "bake_maps_headless": "headless synchronous bake_maps executor (no drawing): operator status reports use rpt_/plural_",
    "bake_maps_operator": "lightweight headless/GUI registration wrapper for angelo.bake_maps (no drawing): operator label, description and EnumProperty items are Blender RNA class text",
    "magnific_media": "Magnific / Freepik async image-finishing worker (no drawing): status/error strings are n_ "
                      "templates translated where Media Studio renders job cards and notices",
    "mcp_store": "OS credential-store persistence for provider MCP OAuth token bundles (no drawing): OS service/label "
                 "identifiers and internal timeout errors stay English",
    "mcp_oauth": "RFC 9728/8414/7591 OAuth 2.1 discovery, dynamic client registration, and token exchange for provider "
                 "MCPs (no drawing): user-facing error strings are n_ templates translated where AI Providers shows them",
    "mcp_client": "Streamable HTTP MCP JSON-RPC 2.0 client for official Media Studio providers (no drawing): user-facing "
                  "error strings are n_ templates translated where AI Providers or Media Studio shows them",
    "mcp_media_args": "Pure schema-driven MCP tool selection, argument projection, and media URL extraction (no drawing, "
                      "no interface text)",
    "mcp_media": "Provider MCP async/sync Media Studio generation worker (no drawing): status/error strings are n_ "
                 "templates translated where Media Studio renders job cards and notices",
    "model_catalog_feed": "Signed remote model catalog verifier and cache (no drawing): English CatalogFeedError "
                          "messages for logs and tests only",
    "model_catalog_sync": "Background startup cache loader and periodic refresh for model_catalog_feed (no drawing)",
    "studio_service_routes": "Media Studio worker routing, resume dispatch, and provider identity helpers (no drawing)",
    "decal": "projects decals onto their hosts (no drawing): its refusals are English for the agent, each with an "
             "n_ template a card or a drop shows translated (decal_spec.shown_text)",
    "decal_images": "reads and marks a person's pictures for decals (no drawing): its refusals are English for the "
                    "agent, each with an n_ template a card or a drop shows translated (decal_spec.shown_text)",
    "team_runtime": "a team or endpoint runtime's launch: its refusals are English RpcErrors (n_ constants where new) "
                    "that the chat translates where it shows them (display_text.shown)",
    "policy_deny_read": "organization and user deny-read policy engine (no drawing): its refusals and notices are n_ "
                        "templates translated where the chat or preferences shows them",
    "policy_sources": "reads Codex and Angelo deny-read policy sources (no drawing): place/detail n_ templates are "
                      "translated by policy_deny_read.refusal_text",
    "policy_claude": "reads Claude Code deny-read settings (no drawing): n_ detail templates are translated by "
                     "policy_deny_read.refusal_text",
    "policy_cloud": "checks Codex cloud policy bundle caches (no drawing): UNCONFIRMED n_ template is translated by "
                    "policy_deny_read.refusal_text",
    "policy_codex": "parses Codex TOML deny-read tables (no drawing, no text)",
    "policy_globs": "globset-compatible path matcher for deny-read rules (no drawing, no text)",
    "policy_owner": "verifies policy file ownership and bounded reads (no drawing, no text)",
    "policy_gate": "process and request choke points for deny-read policies (no drawing, no text)",
    "shelves_migrator_spec": "starter shelf definitions and Migrator Coach workflow table (no drawing): its labels, tips, "
                             "descriptions and coach summaries are n_ constants translated where shelves_migrator_card "
                             "and shelves_migrator_ui display them",
    "deformable_solver_colliders": "scene-scoped collision surface resolver for Live Drape and timeline bakes (no "
                                   "drawing): its refusals are n_ templates in display_text.Text, translated where "
                                   "deformable_solver_ops and garment_live_drape report them",
    "pose_space_rbf": "pose-space RBF corrective shape evaluator and frame-change handler (no drawing): its one "
                      "refusal (RBF_BAKE_REFUSAL) is an n_ constant translated where autofocus bake reports it",
    "markup_message": "the marked-up message's blocks for the model (English); its one refusal, FULL_BOX, is an n_ "
                      "constant its callers translate where they show it",
    "picture_budget": "encodes the viewer's pictures within the chat's limit (no drawing): its one refusal is an n_ "
                      "constant the viewer translates where it shows it",
    "studio_tile_previews": "reads pictures into bounded pixels and textures (no drawing): its refusals are n_ "
                            "constants the viewer translates where it shows them",
    "picture_size": "reads a picture's size and orientation from its header (no drawing): its refusals are n_ "
                    "constants the viewer translates where it shows them",
    "markup_tools": "the picture viewer's session (no drawing): its bound sentences are n_ constants markup_overlay "
                    "translates where it shows them; its ValueErrors are English for its callers",
    "context_folder_grants": "the chats' folder grants: its refusals are exception classes the Folder as context "
                             "operator (context_folder_ui) reports in translated sentences",
    "context_folder_working": "the working folder's disk writes: its refusals are sentences for the model "
                              "(context_folder_write says them), never drawn",
    "script_access": "the sentence and link every offer to run scripts without asking shows: n_ constants that "
                     "chat_cards, trusted_scripts_ui, ui and the AI Providers page translate where they draw them",
    "windows_private": "Windows' private-to-this-user check (no drawing): its one OSError message reaches the "
                       "listener's refusal, an English envelope for the app's model and the CLI, as external_cli's",
    "external_cli_peer": "who is at the other end of a local CLI connection (no drawing): its OSError messages "
                         "become external_cli's English envelopes, never shown",
    "cli_pipe_windows": "the listener's Windows named pipe (no drawing): its OSError messages become external_cli's "
                        "English envelopes for the app's model and the CLI",
    "cli_windows": "how Angelo finds and starts a CLI on Windows (no drawing): its one sentence (SKIPPED, a CLI in a "
                   "folder others can change) is an n_ template; skipped_text wraps it in display_text.Text, which "
                   "the AI Providers page and the setup flow translate where they show it",
    "cli_windows_refusals": "why Angelo won't start a CLI on Windows (no drawing): its refusals carry n_ templates in "
                            "display_text.Text, which the setup flow, the AI Providers page and chat error rows "
                            "translate where they show them",
    "cli_pipe_windows_api": "the Windows named pipe's Win32 constants, prototypes and integrity readers (no drawing): "
                            "its OSErrors become external_cli's English envelopes, as cli_pipe_windows'",
    "external_cli_reasons": "why the apps' listener can't listen, and who holds it (no drawing): n_ templates in "
                            "display_text.Text that the AI Providers page and the host's status translate where they "
                            "show them, English in logs and to apps",
    "external_cli": "the apps' local listener: its refusals are English envelopes for the app's model and the CLI, "
                    "and its log lines; it draws nothing in Angelo",
    "external_cli_files": "the apps' local listener's folders and endpoint record (no drawing): its refusals become "
                          "external_cli's English envelopes for the app's model and the CLI",
    "session_page_ended": "a live page's end after an error: its one notice (FAILED) is an n_ constant the "
                          "conversation shows translated; its reasons are English for the app's model and the log",
    "external_window": "an MCP app's window picture: a grey image and its layout as data, sent to the app; its "
                       "editors' reasons are English for the app's model, and it draws nothing in Angelo",
    "narrowing_ui": "angelo.narrow, an INTERNAL operator that only narrows (grant_operators.rst, \"Scopes\"): its "
                    "label is class text in the template; it shows nothing else",
    "addon_servers": "the AllowAddOnServers guard (no drawing): its one refusal, REFUSED, is an n_ constant translated "
                     "with rpt_ where the add-on reports it",
    "script_confinement": "the agent-script confinement: its refusals are n_ constants the executor and Angelo's "
                          "notices report translated; everything else is markers, file names and log lines",
    "script_confinement_moves": "the confinement stand-in's moved-folder walk: its refusals are agent-facing text "
                                "worded as C's tree refusals (bpy_angelo_guard_confine_tree.cc); no interface text",
    "grant_guard": "only the person's click grants: its three refusals are n_ constants the operators report with "
                   "rpt_; everything else is tokens, event names and a log line",
    "grant_gestures": "binds a dialog to what it acts on: its one refusal (TARGET_CHANGED) is an n_ constant "
                      "grant_guard reports with rpt_; everything else is digests and hold keys",
    "version_carry_over": "moves the agent state to a newer Blender base: its result messages are log and AI Providers "
                          "detail text (English, as the other folder moves'); its two notice titles are n_ constants "
                          "the AI Providers page translates",
    "carry_over_moves": "the carry-over's renames and clash rules: no interface text (its errors reach the AI "
                        "Providers detail as English, like every folder move's)",
    "carry_over_links": "the carry-over's link pinning: no interface text (its errors reach the AI Providers detail as "
                        "English, like every folder move's)",
    "carry_over_leave": "the earlier version's note and choices after a carry-over: the note is the earlier version's "
                        "own file (moved_state_notice translates what it shows), its errors are the log's English",
    "cli_client": "the external angelo command's client: its errors are the command line's English, never interface "
                  "text",
    'update_restart_handoff': 'Committed native updater handoff and revocable process ownership; notices remain translated in update_restart.',
    'fab_browser_windows_store_setup': 'Private Windows Store native root setup and ownership checks; no UI text.',
    'fab_browser_platform': 'Private lazy browser platform dispatcher and explicit native Store lifecycle; no UI text.',
    "handoff_candidates": "neutral historical activity admission and final presentation; no interface text",
    "handoff_full": "owned full-result final projection and work bounds; no interface text",
    "handoff_currency_view": "owned neutral receipt revision filtering and work bounds; no interface text",
    "handoff_bound": "neutral primitive shape and final-work bounds; no interface text",
    "handoff_compose": "bounded machine-facing history composition; no interface text",
    "handoff_excerpt": "bounded machine-facing historical result excerpts; no interface text",
    "handoff_model": "bounded machine-facing result copies; no interface text",
    "handoff_program_copy": "bounded machine-facing typed-program result copies; no interface text",
    "handoff_text": "bounded primitive JSON text entries; no interface text",
    "handoff_unchecked": "bounded machine-facing unverified receipts; no interface text",
    "handoff_labels": "bounded machine-facing historical receipt labels; no interface text",
    "handoff_receipts": "budgeted historical receipt inspection; no interface text",
    "handoff_projection": "bounded primitive and identifier copies; no interface text",
    "handoff_history": "bounded transcript order and host-summary adjacency; no interface text",
    "handoff_json": "bounded primitive JSON and machine-facing refusal codes; no interface text",
    "request_submissions": "private fenced retry ownership; no person-facing sentences",
    "steering": "the pending messages' state (no bpy): its refusals never reach the person (chat_pending.hold checks "
                "first, with translated texts); chat_pending draws every bubble",
    "steering_delivery": "hands the person's steers to a running request: model-facing English only (its heading)",
    "controller_choice": "a connection or model chosen during a turn: its one chat notice is a ui_text.notice "
                         "template, translated where the chat draws it",
    "composer_edit": "the composer's editing as pure functions over the draft (text, caret, selection); no interface "
                     "text of its own",
    "composer_input": "the composer's keys, clicks and drags between the chat's input handler and its editing; no "
                      "interface text of its own",
    "composer_keys": "the composer's per-platform shortcut table (event types and action names, never shown)",
    "composer_scroll": "the composer's scroll offset, wheel, trackpad and scrollbar geometry; no interface text of "
                       "its own",
    "web_world_key": "the World picture's cache key, read from Blender's RNA (property names, never shown); no "
                     "interface text of its own",
    "rail_redraw": "redraw scheduling and per-window badge signatures; no interface text of its own",
    "media_shelf_cover": "applies the remembered shelf state under the start-up cover from a timer; its one "
                         "message is a console line for developers, no interface text of its own",
    "chat_tables": "lays out a reply's markdown table (geometry and runs of the model's own text); no interface "
                   "text of its own",
    "rig_host": "the hand-rigging tools' results and refusals: model-facing English data, no interface text",
    "rig_transfer_armature": "rig-transfer armature cloning, bone refit, and shape-key helpers; no interface text",
    "rig_transfer_backup": "rig-transfer pre-transfer snapshot, batched weight I/O, and restore helpers; no interface text",
    "rig_transfer_digits": "pure-NumPy 5-finger per-digit geometric segmentation for rig transfer; no interface text",
    "rig_transfer_expr": "pure-Python safe AST linear driver compiler for rig transfer; no interface text",
    "rig_transfer_studio_weights": "topology-diffused skin weights and procedural fallback for Angelo Studio Donor; no interface text",
    "hand_pose": "hand pose solving for the rig tools: model-facing English results, no interface text",
    "input_policy": "which modal operators hold a canvas's input; returns Blender's operator names, which the chat "
                    "translates (Blender's Operator context) where it shows them",
    "chosen_tools_host": "performs the person's chosen tools; its outcome text is model-facing data, and its chat "
                         "rows are notice() templates",
    "job_render_video": "an MP4 render's encode phase: model-facing English reasons; its one card reason is an n_ "
                        "constant job_chat translates",
    "job_mocap_video": "isolated video-to-character mocap background runner and scene apply helpers (no drawing): "
                       "job progress labels are n_ constants translated where job_chat or animator_pack_card shows them",
    "flow_spec": "model-facing flow tool schema and node templates",
    "voice_dictate": "cross-platform offline voice dictation helper discovery and IPC (no drawing): status/label constants are n_ strings translated where voice_ui shows them",
    "gsplat_edit_ops": "3DGS cropping, relighting, compositing and mesh-to-3DGS backend with lightweight Blender operator wrappers (no drawing): operator reports use rpt_",
    "gsplat_quad_pbr": "3DGS-to-quad-mesh + PBR baking backend with lightweight Blender operator wrapper (no drawing): operator reports use rpt_",
    "node_graph_coauthor": "Geometry Nodes and OpenPBR graph auto-layout backend with lightweight Blender operator wrapper (no drawing): operator reports use rpt_",
    "node_graph_layout": "pure-Python size-aware left-to-right Blender node tree layout orchestration; no interface text",
    "node_graph_bounds": "pure-Python Blender 5.3.1 anchor-aware node bounds, allowlist checks, and sweep-line overlap helpers; no interface text",
    "node_graph_layout_dag": "pure-Python Sugiyama left-to-right DAG layout solver; no interface text",
    "node_graph_auto_layout": "synchronous post-script, post-program, and post-action node graph layout hooks; no interface text",
    "semantic_asset_agent": "semantic local asset search and scene pull backend with lightweight Blender operator wrapper (no drawing): operator reports use rpt_",
    "semantic_asset_index": "SQLite/float16 visual and text local asset indexer with lightweight Blender operator wrapper (no drawing): operator reports use rpt_",
    "visual_3d_diff": "3D checkpoint vertex/shader/keyframe diff and heatmap backend with lightweight Blender operator wrapper (no drawing): operator reports use rpt_",
    "vrm_sandbox": "VRM 1.0 import, Verlet SpringBone preview and audio lip-sync backend with lightweight Blender operator wrappers (no drawing): operator reports use rpt_",
    "flow_templates": "bundled flow templates: titles and summaries are n_ constants drawn by flow_open, the + menu and "
                      "Media Studio; prompts and step names are model-visible English",
    "flow_graph": "flow evaluation, no drawing ('layout' appears only in a docstring)",
    "flow_parts": "parts-sheet geometry, no drawing ('layout' appears only in a docstring)",
    "studio_workflow_view": "what the Workflows tab shows (pure, no drawing); its part-kind titles are n_ constants "
                            "drawn by studio_workflows",
    "character_compose": "Place Character's scene code, no drawing ('layout.' is the character_layout module)",
    "parts_ground": "Fit to My Image's request and reply: its prompt is model input (English); the notices of its "
                    "failures are n_ templates in studio_enhance",
    "ui_text": "the translation helpers themselves; no interface text of their own",
    "face_rig_blender": "Face Expressions' Blender data layer: its refusals are n_ templates raised as "
                        "display_text.Text, translated where an operator reports them; it draws nothing",
    "face_rig_capture": "a face-tracking take's reader: its refusals are n_ templates raised as display_text.Text, "
                        "translated where the import reports them; it draws nothing",
    "face_rig_spec": "the landmark and shape tables: names shown on the card are n_ constants, and validation "
                     "refusals are n_ templates raised as display_text.Text; it draws nothing",
    "worker_sessions": "starts the lead's workers: its brief and status are model-facing English; the rail draws "
                       "the states it reads",
    "worker_queue": "worker places: its start answer and a parked chat's refusal are model-facing English; its one "
                    "chat notice is an n_ template shown through display_text",
    "save_failure": "why a save failed and what to do: n_ sentences as display_text.Text, English in a tool's "
                    "result and a stored diagnostic, translated whole where a row shows one to a person",
    "worker_ending": "why a worker stopped for good: n_ reasons as display_text.Text, model-facing as English and nested "
                     "in a parked chat's restart notice (translated whole where shown); it draws nothing",
    "worker_save_recovery": "failed-save recovery: model-facing status facts and n_ chat notice templates",
    "worker_chat_lifecycle": "a worker chat's ops (open, close, hold, lease): its errors are log and model-facing "
                             "English; its one chat notice (an open that failed) is an n_ template shown as a notice",
    "worker_merge_gate": "a merge's worker holds and leases: its refusals are model-facing English; its one chat "
                         "notice (a merge a worker did not let read) is an n_ template shown as a notice",
    "worker_mirror": "a worker-hosted chat's mirror: its refusals are n_ templates raised as display_text.Text, which "
                     "the chat translates where it shows them; it draws nothing",
    "worker_mirror_ops": "a mirror's asynchronous chat ops: its chat rows are n_ notice() templates and its status "
                         "word an n_ constant; it draws nothing",
    "worker_mirror_pins": "the lead's pinned route and approval of a worker chat: its one chat row (TAMPERED) is an n_ "
                          "notice() template; its log line is English; it draws nothing",
    "worker_paths": "how long a worker's file paths get: its refusal (TOO_LONG) is an n_ notice() template for the "
                    "lead's chat, and the same English sentence goes to the model",
    "worker_part_failures": "a worker's failed part save: its one chat row (UNSAVED) is an n_ notice() template; its "
                            "log line is English; it draws nothing",
    "worker_mirror_settle": "an unanswered Approve settled from the worker's account: its one chat row (LOST) is an "
                            "n_ notice() template; it draws nothing",
    "runtime_relay": "a worker's model runtime launches through Angelo: the n_ notice() template of a launch Angelo "
                     "refused, kept by the chat's error row",
    "worker_reasons": "why a worker chat's request did not go through: n_ reason templates nested in chat notices "
                      "(translated whole where shown); its log lines are English; it draws nothing",
    "goal_text": "a goal round's request is model-facing English; its chat notices are n_ templates shown through "
                 "display_text, and its round row is built with iface_ at display time",
    "goal_loop": "a held goal's rounds: no interface text of its own (goal_text words its notices)",
    "worker_resume": "the worker-done event: its request is model-facing English; its one chat notice (a send that "
                     "failed) is an n_ template shown through display_text",
    "worker_routing": "which document a chat works on: its refusals are model-facing English; its chat notices (why "
                      "a worker's turn ended, a message not sent) are n_ templates shown through display_text",
    "live_view": "links worker parts into Angelo's live scenes; only log lines, no interface text",
    "worker_merge": "merges workers' parts: its refusals and results are model-facing English, and its 'layout' is a "
                    "worker's reported scene layout, not Blender's UI layout",
    "worker_merge_place": "placement transforms, view-layer visibility, and embedded-script inspection for worker_merge: "
                          "draws nothing; its 'layout' is a worker's scene layout, not Blender's UI layout",
    "worker_direct_client": "background worker process RPC client for direct MCP/CLI calls and external parts: draws "
                            "nothing; its 'layout' is a worker's scene layout, not Blender's UI layout",
    "external_parts_fs": "pure layout summaries, placement conversion, and private part-folder helpers for external_parts: "
                         "draws nothing; its 'layout' is a worker's scene layout, not Blender's UI layout",
    "worker_placement": "checks where a merge placed each copy: its reasons are model-facing English",
    "worker_material_reach": "finds what a material swap would reach (dependencies, renders): returns data to the "
                             "merge and draws nothing; its refusals are model-facing English",
    "session_rail_input": "input routing for the session rail and live views; its operator's label and description "
                          "Blender translates itself, and it draws nothing",
    "session_rail_strip": "pure layout of the Sessions panel's strips (the session rail's tiles side by side); no "
                          "interface text of its own (session_rail_draw draws and translates it)",
    "rtl_text": "right-to-left text processing; no interface text of its own",
    "rtl_isolate": "isolated units in right-to-left text (marks and remembered lines); no interface text of its own",
    "rtl_resolve": "direction of signs, numbers and paired punctuation in right-to-left text; no interface text",
    "format_tokens": "format field tokenizer shared by right-to-left layout and catalogue validation; no interface text",
    "canvas_key_gestures": "per-window physical key-gesture state for canvas focus; no interface text of its own",
    "pixel_art_export_io": "same-folder staged output and paired rollback I/O for pixel_art_export; no interface text",
    "canvas_rtl": "right-to-left canvas drawing; no interface text of its own",
    "canvas_wrap": "incremental wrapping of already-localized canvas text; no interface text of its own",
    "text_layout": "line breaking; no interface text of its own",
    "composer_fit": "the composer toolbar's geometry (callers pass its text already translated); no interface text",
    "text_words": "words and sentence ends of already-localized text (text_layout's helpers); no interface text",
    "chat_add_layout": "the + menu's geometry (callers pass its text already translated); no interface text of its own",
    "plus_glyphs": "the + menu's glyphs, shapes and strokes only; no interface text of its own",
    "scene_glyphs": "the + menu's sky, light, autofocus and decal tiles, shapes and strokes only; no interface text",
    "provider_registry": "provider metadata; only marks the provider group names that Preferences shows",
    "provider_specs": "provider metadata table; only marks the plan_terms notes shown in AI Providers",
    "studio_assets": "Media Studio's asset files: marks the two catalogue names (n_) Blender's Asset Browser shows; "
                     "asset names, descriptions and tags are the person's prompts, the rest file contents",
    "studio_assets_host": "writes the catalogue names in the interface language (iface_); no interface of its own",
    "media_place": "places Media Studio items for media_drop; its refusals are n_ constants media_drop shows with "
                   "error_text, the rest data names",
    "studio_assets_space": "the Asset Browser library's files and size (shown with ui_formats.format_bytes); no "
                           "interface text, only file contents",
    "studio_assets_landing": "packs the pictures of appended Media Studio image assets; no interface text, only log "
                             "lines",
    "studio_files": "reads and writes the asset library's files without losing what is in them; no interface text",
    "font_watch": "rebinds the canvases' fonts after Blender reloads its own; no interface text",
    "top_bar_fit": "measures labels its callers already translated, to size their top-bar buttons; no text of its own",
    "job_manager": "background-job lifecycle: its refusals are model-facing English; the receipt notes it marks "
                   "with n_ are stored English and translated where the job card shows them",
    "job_runners": "render and export jobs: refusals are model-facing English; marked reasons and notes are "
                   "translated where the job card shows them",
    "job_render_region": "the region render job: refusals are model-facing English; marked notes are translated "
                         "where the job card shows them",
    "job_uv_layout": "the UV_LAYOUT job: refusals are model-facing English; marked reasons and notes are translated "
                     "where the job card shows them",
    "job_uv_layout_spec": "the UV_LAYOUT job's request and receipt: model-facing English only",
    "uv_layout": "UV Layout's unwrap and pack steps: refusals a person can meet are uv_layout_refusals templates the "
                 "operator reports translated; spec errors only scripts meet stay model-facing English",
    "uv_layout_job": "drives UV Layout's packs as jobs: its failure reasons are model-facing English; no interface text",
    "uv_layout_context": "the context members a UV Layout run's steps get (an override; no drawing, no text)",
    "bake_maps_card_unwrap": "Bake Maps' Unwrap action (no drawing): its refusal is launch_view's n_ constant, formatted "
                             "with iface_ onto the card's error, which the card shows",
    "launch_targets": "which active and selected objects a launcher acts on (no drawing): its refusal is card_scene's "
                      "n_ constant, formatted with iface_ where it is raised",
    "pixel_art_thumbnail": "the Pixel Art card's result thumbnail as a GPU texture (draws pixels, no text)",
    "launch_view": "whether a viewport still shows a launch's view layer (no drawing): its refusal is an n_ constant "
                   "formatted with iface_ where it is raised, shown by the tool or card that reports it",
    "uv_layout_math": "UV Layout's pure geometry and tile arithmetic; no text",
    "bevel_edit_preview": "owns temporary meshes for the native preview; no interface text",
    "bevel_edit_revision": "reads geometry and bindings for the card's commit guard; no text",
    "bevel_edit_watch": "closes the Edit Bevels card across Undo, Redo and mode changes (handlers); no text",
    "detail_insert_footprint": "clips and connects the occupied detail projection; no interface text",
    "detail_insert_seal": "identifies and closes compatible base rims; no interface text",
    "detail_insert_stage": "owns the private Exact operands and their provenance; no interface text",
    "detail_insert_users": "checks the source's ID users before deletion; no interface text",
    "detail_insert_ops": "the agent's insert_detail operation, declared for the shared typed-operation pattern: its "
                         "parameter descriptions and checks are model-facing English; no interface text",
    "detail_insert_surface": "Follow Surface projected height casts, sheet coverage and seam checks; no text",
    "bevel_edit_ops": "the agent's bevel_edit operation, declared for the shared typed-operation pattern: its "
                      "parameter descriptions and checks are model-facing English; no interface text",
    "uv_layout_stack": "UV Layout's stacking of congruent islands (copies, their keys and parts); no text",
    "uv_layout_snapshot": "UV Layout's mesh snapshot and its restore (topology, UV layers, corners, selection); no text",
    "pixel_art": "Pixel Art's set-up steps: a refusal the person can meet is an n_ template the operator reports "
                 "translated (Refusal); parameter refusals only a script can cause are model-facing English",
    "pixel_art_bake": "bakes a mesh's look into its pixel-art texture: its refusal is pixel_art's translated "
                      "template; no interface text of its own",
    "pixel_art_history": "Pixel Art's paint settings around its Undo step (mode, interpolation, canvas, palette); no "
                         "text",
    "pixel_art_layout": "Pixel Art's private layout mesh, unwrap, unfold and UV checks: its refusals are pixel_art's "
                        "translated templates; no text of its own",
    "pixel_art_surface": "Pixel Art's surface measurements and the visible-texture read-back the verifier uses; no "
                         "text",
    "pixel_art_math": "Pixel Art's palette, texel and texture-size arithmetic: refusals are model-facing English; no "
                      "interface text",
    "pixel_art_ops": "the agent's pixel_art operation and its checks: parameter descriptions, check details and the "
                     "palette file's lines are model-facing or file English; no interface text",
    "uv_layout_ops": "the agent's uv_layout operation, declared for the shared typed-operation pattern: its parameter "
                     "descriptions and checks are model-facing English; no interface text",
    "job_bakes": "bake jobs: refusals are model-facing English; marked reasons and notes are translated where the "
                 "job card shows them",
    "job_bake_maps": "texture-set bake job: refusals are model-facing English; marked reasons and notes are "
                     "translated where the job card shows them",
    "job_settings": "job setting and resource recovery: the marked recovery warning is translated in the status bar",
    "bake_maps_facts": "texture-set admission facts and storage checks: refusals are model-facing English; the marked "
                       "binding refusal is translated where the job card shows it",
    "bake_maps_lifecycle": "texture-set launch and cleanup (no drawing): marked refusals are translated where the job "
                           "card shows them",
    "bake_maps_plan": "texture-set planning: refusals are model-facing English; the marked one is translated where "
                      "the job card shows it",
    "bake_maps_steps": "texture-set bake steps (Blender data, no drawing): the marked failure is translated where the "
                       "job card shows it",
    "bake_maps_scratch": "the identity of a texture set's scratch images and their cleanup (Blender data); no text",
    "bake_maps_writers": "texture-set admission's busy-file check (no drawing): its marked sentences and job kinds are "
                         "translated where the Bake Maps card shows the refusal (bake_maps_text)",
    "bake_maps_card_use": "Use Baked Material's checks and writes (no drawing): its refusals are card_identity's n_ "
                          "constants, translated for the card's notice",
    "card_identity": "holds a card's data-blocks by session id (no drawing): its one refusal, GONE, is an n_ constant "
                     "the cards translate where they show it",
    "face_rig_card_run": "the Face Expressions card's steps (no drawing): it translates face_rig_card's and "
                         "card_scene's n_ constants for the card's notice, and marks none of its own",
    "bake_maps_spec": "the Bake Maps job's spec and refusal constants (no drawing): its marked failure is translated "
                      "where the job card shows it",
    "job_retopology": "Retopology job: refusals are model-facing English; its marked notice is translated where the "
                      "job card shows it",
    "motion_models": "the motion models' pinned catalogue: licence titles, notices and attributions are legal text "
                     "and product names shown verbatim, as the licences require; the marked summaries are translated "
                     "where the Motion from words card shows them",
    "job_motion": "the MOTION job: refusals are model-facing English; its marked notes are translated where the "
                  "job card shows them",
    "job_motion_combo": "the local MOTION recipe's admission errors are translated by its card",
    "job_motion_between": "the MOTION job's in-between: refusals are model-facing English; its marked notes are "
                          "translated where the job card shows them",
    "motion_conditions": "what a motion job holds to its hand-over: refusals are model-facing English; their "
                         "marked templates are translated where the job card shows them",
    "motion_between_control": "the In-between's control-rig checks: refusals are model-facing English; their marked "
                              "templates are translated where the job card shows them",
    "motion_between_switches": "the In-between's switch-dependency and constancy checks (split from "
                               "motion_between_control; no drawing): refusals are model-facing English; its marked "
                               "template (SCENE_INPUTS) is translated where the job card shows it",
    "motion_control_rig": "a control rig worked out for a motion job: its refusal is model-facing English; the marked "
                          "template is translated where the job card shows it",
    "job_fluid": "Mantaflow bake jobs: refusals are model-facing English; marked reasons and notes are translated "
                 "where the job card shows them",
    "job_desktop_prefs": "the job_desktop preference properties, whose names and descriptions Blender translates "
                         "itself; the AI Providers page shows them",
    "render_extensions": "add-on or script Python a render or bake runs: refusals are model-facing English; the "
                         "queued-change and background-engine reasons it marks with n_ are translated where the job card "
                         "shows them",
    "job_host": "the job tools' executor adapter and scene guard: refusals are model-facing English; the locked-turn "
                "error is a display_text.Text translated where the chat shows it",
    "job_recovery": "an animation render's frames kept after a crash: receipt notes are model-facing English; the "
                    "notes and resume reasons it marks with n_ are translated where the job card shows them",
    "job_resume": "rendering the frames a kept render lacks: its refusal reasons are marked with n_ and translated where "
                  "the job card shows them",
    "job_render_keep": "an animation render's end that keeps its finished frames: reasons and notes are model-facing "
                       "English, marked with n_ and translated where the job card shows them",
    "web_compat": "web export findings: marked templates (n_) the preview page translates with render(); codes, "
                  "node labels and object names are data",
    "web_export": "web export settings and reports: model-facing English, marked notes (n_) translated on the page",
    "godot_link_assets": "Godot asset rules and refusals: English the Godot plugin shows (its text is English)",
    "engine_link_assets": "shared engine-link asset rules; refusal texts come from each engine's adapter",
    "engine_detect": "which engines run or are installed: process names and paths, never shown",
    "engine_suggest": "when to suggest the engine link, and the agent's model-facing English note",
    "feature_guide": "model-facing English: the FEATURES lookup's entries",
    "feature_guide_scene": "model-facing English: the FEATURES lookup's scene, modelling, UV and rigging entries",
    "feature_guide_v230": "model-facing English: the FEATURES lookup's v2.3.0 Anime, Hand Grab and Shape Key Toolkit entries",
    "w3_card_glyphs": "pure 32 px vector glyph drawing for the v2.3.0 cards in the + menu and card headers; no text",
    "feature_guide_types": "the FEATURES entry type and its examples' placeholders: model-facing English",
    "app_feature_spec": "model-facing tool schema",
    "app_feature_host": "the agent tool's host route; results and refusals are model-facing English",
    "engine_link_tool_spec": "model-facing tool schema",
    "download_spec": "model-facing tool schema and guidance",
    "download_checks": "address classes, file types and names; reasons are model-facing words",
    "download_fetch": "the transfer on a worker; refusals are model-facing English",
    "download_tool": "the agent tool's host route; results and refusals are model-facing English",
    "download_folders": "which folder a download lands in; no text of its own",
    "download_names": "which names the proxy may resolve for a download; no text of its own",
    "attachment_refusal": "rewrites a script's refusal for the model (English); its person headline, PERSON, is an "
                          "n_ constant activity_text translates where it shows it",
    "attachment_folder": "a folder file's private copy, read on its own thread; refusals are model-facing English",
    "attachment_import": "Angelo's own import of an attachment's copy; refusals and notes are model-facing English",
    "attachment_file": "the agent tool's host route: its spec, results and refusals are model-facing English (its card "
                       "is attachment_approvals')",
    "approval_families": "which module writes a family's card, and each card's chip (marked with n_ here or in "
                         "its family's module)",
    "engine_link_tool_host": "the agent tool's host route; results and refusals are model-facing English",
    "engine_link_facts": "the link's facts for the agent; protocol codes, no text of its own",
    "engine_link_agent": "what the agent's tools ask of the link; refusals are model-facing English",
    "engine_link_saves": "a write-back's end: protocol frames whose English the engines' plugins show",
    "web_host": "the agent tool's host route; refusals and results are model-facing English",
    "engine_rules": "engine preflight rules: model-facing English findings, sources and versions; the fix card's "
                    "own text is engine_fix_approvals",
    "engine_collision_rules": "the preflight's collision naming rules produce model-facing English findings",
    "engine_facts": "reads a scene into plain facts for engine_rules; no text of its own",
    "engine_winding": "vectorized mesh face-winding and inward-shell analysis for engine_facts; no text of its own",
    "engine_winding_rules": "engine preflight flipped/inward-face rules: model-facing English findings; card text is in engine_export_card",
    "job_retopology_spec": "retopology long-job parameter bounds and receipt builders; no text of its own",
    "server_pool_worker": "headless server worker command, environment, and RSS helpers; no text of its own",
    "server_worker_pool": "headless server warm worker pool scheduling and memory admission; no text of its own",
    "engine_fixes": "the preflight's typed fixes: changes and refusals are model-facing English",
    "engine_reimport": "the re-import comparison: findings are model-facing English; its collection name is data",
    "engine_preflight": "the preflight's profiles and reports: model-facing English",
    "engine_preflight_link": "the background preflight after an engine-link save: no text of its own",
    "engine_findings": "groups the preflight's findings for tool results: model-facing English",
    "engine_export": "the engine export and its read-back: reports are model-facing English; the person's card "
                     "is engine_export_card",
    "engine_export_errors": "closed refusal reasons marked with n_ for translation where cards and chat rows show "
                            "them. Raw exporter diagnostics go to the local log",
    "engine_export_files": "descriptor-relative export staging and publication. The user-facing failures are in "
                            "engine_export_errors",
    "engine_export_state": "restores window and scene state. Export routes turn internal exceptions into fixed reasons",
    "engine_export_takes": "matches source and imported takes for the export comparison",
    "engine_export_fbx": "reads animation stack identities and targets from the exported FBX for verification",
    "engine_reimport_detail": "the read-back's deeper comparison: findings are model-facing English",
    "fbx_import": "chooses the FBX importer for Angelo's own imports: no text of its own",
    "fbx_textures": "opens external textures through the held directory chosen by the importer",
    "fbx_file": "classifies FBX headers and reads file-reference tokens",
    "fbx_binary_scan": "the bounded scan of binary FBX file references for Fab and Team Library admission",
    "file_place": "tells approval cards which folder the chat uses and whether its output name is taken",
    "export_snapshot": "a private copy of a written file for a background check: no text of its own",
    "web_readback": "the web export's background read-back: its chat notices are marked with n_ and translated where "
                    "the chat shows them; the preflight observation is model-facing English",
    "engine_check_spec": "model-facing tool schema",
    "engine_check_host": "the agent tools' host route; results and refusals are model-facing English; the Undo "
                         "entry is English, as Blender's own are",
    "skeleton_profiles": "the engine skeleton profiles and their sources: model-facing English data",
    "skeleton_roles": "maps an armature's bones to humanoid roles; its notes are model-facing English",
    "skeleton_upper": "the upper body's roles for skeleton_roles; its notes are model-facing English",
    "skeleton_export": "models the skeleton an exporter writes; no text of its own",
    "skeleton_checks": "engine-skeleton findings: marked templates (n_) the report card translates with render(); the agent reads them filled in English",
    "skeleton_pose": "engine-skeleton findings: marked templates (n_) the report card translates with render(); the agent reads them filled in English",
    "skeleton_match": "engine-skeleton findings: marked templates (n_) the report card translates with render(); the agent reads them filled in English",
    "skeleton_unreal": "Unreal's auto-characterisation model; no text of its own",
    "skeleton_check": "runs the skeleton checks into a report: model-facing English",
    "skeleton_facts": "reads an armature into plain facts for skeleton_check; no text of its own",
    "skeleton_check_spec": "model-facing tool schema",
    "skeleton_check_host": "the agent tool's host route; refusals and results are model-facing English",
    "web_export_spec": "model-facing tool schema",
    "web_facts": "reads a scene into plain facts for web_compat; no text of its own",
    "web_merge": "joins glTF primitives; no text of its own",
    "web_shader_spec": "web shader definitions: uniform names, GLSL and extras are data",
    "view_web": "the WEB picture source; its results and refusals are model-facing English",
    "web_preview_server": "HTTP server: headers, paths and protocol constants",
    "job_exports": "USD and Alembic export jobs: refusals are model-facing English; marked reasons are translated "
                   "where the job card shows them",
    "job_outputs": "anchored job output publication: its refusals are model-facing English; the fixed reasons it "
                   "marks with n_ are translated where the job card shows them",
    "data_read_values": "model-facing value encoding of angelo_read_data: it names the RNA property bl_label "
                        "among the label properties and draws nothing",
    "plan_recovery": "what a stopped request left, for the model's next turn (English); its chat row is a ui_text.notice "
                     "of the n_ constant STOPPED (or stopped_request.DECISION_ROWS after the person's own decision), "
                     "drawn translated by display_notice, with stopped_request's view",
    "script_errors": "a reviewed script that raised: its tool result is model-facing English; the three chat rows "
                     "are notices, translated where the chat shows them",
    "view_editor": "editor captures of angelo_view: results and refusals are model-facing English; the chat row "
                   "announcing a capture is a notice, translated where the chat shows it",
    "cache_affinity": "cache-affinity keys and the agent runtime's support check are wire data; the check's three "
                      "failures are notices, translated where the chat shows the error",
    "agent_runtime": "which Codex runs and with what command line; its refusals (no flag, a refused command line, a "
                     "missing runtime) are display_text.Text errors and its own-Codex note a notice, translated where "
                     "the chat shows them",
    "unsent_loss": "the retry of a request whose runtime ended before it sent anything; its log lines are English, "
                   "and the one chat error it raises is a notice, translated where the chat shows it",
    "codex_login": "the Codex login file's stamp; the one chat error a person reads (an unreadable sign-in file) "
                   "is a notice, translated where the chat shows it",
    "settings_import": "copies a Blender user folder; its product names and error texts go to the log, and the "
                       "cards that show the result translate their own words (settings_import_card)",
    "settings_import_apply": "applies a settings import; it only prints English log lines, and the notice that "
                             "reports the result is worded in settings_import_card",
    "blender_folders": "names stock Blender's user folders; no interface text",
    "base_mesh_thumbs": "draws the base meshes' preview pictures in the + menu rows; no interface text",
    "base_mesh_downloads": "downloads and caches optional Human Base Meshes by pinned SHA-256; error text lives in chosen_tools",
    "chrome_guard": "keeps Angelo's own editors without stock header, sidebar and toolbar; no interface text",
    "top_bar_anchor": "where the top bar's Chat button is drawn, for the hint, the Flows popup and GUI suites; no interface text",
    "layout_after": "runs Studio and Flows entries once a layout change has settled; it only prints English log lines",
    "conversation_name": "a chat's automatic name derived from its first request (data, never translated); no interface text",
    "conversation_title": "a chat's own name, cleaned (the person's data, never translated); no interface text",
    "conversation_search": "searches chat titles and requests (the person's and the model's words); no interface text",
    "pdf_text": "reads an attached PDF's text in a child process: its codes are model-facing English, and the chip's "
                "reasons for them are references' n_ constants",
    "pdf_text_worker": "the PDF reader's child process: JSON answers to pdf_text, no interface text",
    "chat_input_blocked": "records which tool holds a chat's window for chat_view's notice; no interface text",
    "chat_input_routing": "routes native events by window, focus and hit geometry; uses event identifiers and "
                          "state keys, and delegates visible feedback to the canvas and composer",
    'native_recovery': 'native recovery capability protocol and model-facing fail-closed admission error',
    'shape_key_state': 'one exact account of a shape-key datablock for object revisions; model-facing data, no interface text',
    'chat_key_arming': 'press-owned keyboard activation and approval ownership; no interface text',
    "pdf_darwin_watchdog": "PDF-only sampled Darwin physical-footprint accounting/admission; no UI text",
    'fab_approval': 'Private immutable local Fab approval snapshots and sanitized presentation facts; no interface text',
    'fab_browser_account': 'Private typed Fab account observations; never interface text or proof by shape',
    'fab_browser_account_page': 'Private worker-owned Fab account/listing/download observation and lifecycle; no app interface text',
    'fab_browser_connection': 'Worker-owned browser connection/public metadata and closed pending account producers; no UI text',
    'fab_browser_background': 'Worker-owned Fab browser window placement and page layout over CDP; no UI text',
    'fab_browser_connection_search': 'Worker-owned public Fab search on the browser connection (metadata only); no UI text',
    'fab_browser_diagnostics': 'Private bounded browser lifecycle diagnostics; no interface text',
    'fab_browser_download': 'Private worker-owned Fab account/listing/download observation and lifecycle; no app interface text',
    'fab_browser_download_file': 'Private worker-owned Fab account/listing/download observation and lifecycle; no app interface text',
    'fab_browser_identity': 'Private worker-owned Fab account/listing/download observation and lifecycle; no app interface text',
    'fab_browser_listing_owner': 'Private worker-owned Fab account/listing/download observation and lifecycle; no app interface text',
    'fab_browser_listing_page': 'Private worker-owned Fab account/listing/download observation and lifecycle; no app interface text',
    'fab_browser_ownership': 'Exact process/profile/window identity and drain proof; no UI text',
    'fab_browser_process': 'Owned Mac browser/CDP worker process lifecycle; no UI text',
    'fab_browser_profile': 'Private browser profile storage and credential lifetime; no interface text',
    'fab_browser_selected': 'Private worker-owned Fab account/listing/download observation and lifecycle; no app interface text',
    'fab_browser_selected_control': 'Private worker-owned Fab account/listing/download observation and lifecycle; no app interface text',
    'fab_browser_transport': 'Worker-only Fab transport and credential-free closed model failures; no UI text',
    'fab_browser_variants': 'Private immutable actual Fab listing and selected-file records; no interface text',
    'fab_host': 'Main-thread cached facade and worker-owned Fab connection/Session lifecycle; no drawing or translated literals',
    'fab_host_jobs': 'Bounded Fab operation, cancellation and result lifetime owner; no interface text',
    'fab_host_state': 'Bounded primitive Fab display facts and closed reason codes; no interface text',
    'fab_host_wiring': "The Fab host's default native check, Session factory and transport observation; no interface text",
    'fab_library_agent': 'Library tool routing; model-facing outcomes and individually translated human overlay notices',
    'fab_native_job': 'Model-facing typed GLB pending transaction and exact native/cache cleanup ownership',
    'fab_browser_download_file_windows': 'Private Windows browser process/profile/pipe/evidence owner; no application interface text or account authority',
    'fab_browser_manual_close': 'Bounded Fab operation, cancellation and result lifetime owner; no interface text',
    'fab_browser_manual_connection': 'Bounded Fab operation, cancellation and result lifetime owner; no interface text',
    'fab_browser_manual_window': 'Bounded Fab operation, cancellation and result lifetime owner; no interface text',
    'fab_browser_pipes_windows': 'Private Windows browser process/profile/pipe/evidence owner; no application interface text or account authority',
    'fab_browser_process_windows': 'Private Windows browser process/profile/pipe/evidence owner; no application interface text or account authority',
    'fab_browser_profile_metadata_windows': 'Private Windows browser process/profile/pipe/evidence owner; no application interface text or account authority',
    'fab_browser_profile_session_windows': 'Private Windows browser process/profile/pipe/evidence owner; no application interface text or account authority',
    'fab_browser_profile_windows': 'Private Windows browser process/profile/pipe/evidence owner; no application interface text or account authority',
    'fab_browser_windows_proof': 'Private Windows browser process/profile/pipe/evidence owner; no application interface text or account authority',
    'fab_login_transition': 'Bounded Fab operation, cancellation and result lifetime owner; no interface text',
    "program_cleanup": "immutable stage cleanup ownership, native residue tracking and admission gate; model-facing refusals, no interface text",
    "char_precision_spec": "Character Precision specs and typed schemas; marks only menu/card labels with n_, draws nothing",
    "cloth_fabric_library": "cited ISO/ASTM real-world textile parameter library; marks only fabric labels with n_, draws nothing",
    "cloth_refit_pipeline": "clothing refit alignment and drape pipeline; draws nothing, its rpt_ templates are reported by operators",
    "deformable_solver_spec": "unified deformable physics specs and typed schemas; marks only card/solver labels with n_, draws nothing",
    "garment_studio_spec": "Garment Studio specs and typed schemas; marks only garment block labels with n_, draws nothing",
    "cloth_fabric_kes": "KES-inspired orthotropic directional cloth parameter library and solver conversion; no drawing, no interface text",
    "deformable_native_ctypes": "ctypes ABI bindings for libbf_intern_angelo_deformable; no drawing, no interface text",
    "deformable_ortho_cloth": "orthotropic UV membrane, directional bending, GSM mass and seam puckering buffers; no drawing, no interface text",
    "deformable_solver_numpy": "vectorized NumPy fallback cloth and dihedral bending solver; no drawing, no interface text",
    "garment_pattern_editor": "pure-Python 2D Pattern CAD Editor state, undo/redo and picking; draws nothing (UI strings live in garment_pattern_editor_layout/draw/input)",
    "garment_pattern_editor_sim": "live 2D<->3D GPU drape session and force-grab bridge for the 2D Pattern CAD Editor; no drawing, no interface text",
    "garment_pattern_graph": "2D CDT pattern tessellation, curve smoothing and seam pairing engine; no drawing, no interface text",
    "garment_pattern_graph_mesh": "multi-panel Blender garment mesh builder and topology-aware snapshot store; no drawing, no interface text",
    "garment_pattern_placement": "3D body-frame garment panel placement and slice-conforming wrap geometry; no drawing, no interface text",
    "garment_pattern_sim": "unified GPU/CPU pattern cloth simulation builder and drape quality verdict; no drawing, no interface text",
    "garment_pattern_templates": "declarative 2D garment starter templates and graph connectivity checks; no drawing, no interface text",
    "vrm_validate": "pre-export VRM 1.0/0.x model validator (no drawing): validation findings are English diagnostics; its 8 morph-target titles/fixes are n_ constants translated where VRM panels show them",
    "cloth_to_bones": "cloth simulation to lightweight phone bone chains backend + operator wrapper (no drawing): operator label/props are Blender RNA class text and report uses rpt_",
    "cloth_visibility_audit": "full-ROM multi-camera clothing visibility & poke-through audit engine + operator wrapper (no drawing): operator labels/reports use Blender RNA class text and n_/rpt_",
    "garment_darts": "geometric fabric-removing dart cutouts, size grading and kimono pattern-graph block (no drawing): marks only block/size labels with n_",
    "hair_multiview_program": "staged scene-program kernels and Blender operators for Multi-View Hair Trace (no drawing): operator labels/reports use Blender RNA class text and n_/rpt_",
    "headless_session_batch": "headless MCP session alias persistence and multi-program batching (no drawing): model-facing English errors only",
    "headless_worker_helpers": "headless MCP worker lifecycle and post-preview helpers (no drawing): model-facing English notes only",
    "jupiter_geom_jit": "sandboxed Python-AST to Fused-SSA geometry compiler (no drawing, no interface text)",
    "phone_model_pipeline": "Full Model to Phone Model pipeline + operator wrapper (no drawing): operator label/props are Blender RNA class text and report uses rpt_",
    "ref_camera_solve": "landmark 6-DoF camera solver and reference camera check operator (no drawing): operator label/props are Blender RNA class text and technical diagnostics",
    "workspace_focus": "adaptive artist discipline profile definitions and JSON persistence (no drawing): marks all user-facing labels, summaries, chat examples and shelf labels with n_",
}

# C/C++ files that differ from Blender 5.2.2 and carry interface text (repo-relative, as the extractor records them).
CPP_FILES = tuple(ROOT / path for path in """
source/blender/editors/space_console/space_console.cc
source/blender/makesrna/intern/rna_screen.cc
source/blender/makesrna/intern/rna_userdef.cc
source/blender/windowmanager/intern/wm_splash_screen.cc
source/blender/editors/sculpt_paint/mesh/sculpt_ops.cc
source/blender/editors/sculpt_paint/mesh/sculpt.cc
source/blender/makesrna/intern/rna_mesh.cc
source/blender/makesrna/intern/rna_object_api.cc
source/blender/makesrna/intern/rna_space.cc
source/blender/makesrna/intern/rna_wm_api.cc
source/blender/editors/object/object_shade_bake.cc
source/blender/editors/screen/screen_ops.cc
source/blender/editors/asset/intern/asset_angelo_media.cc
source/blender/editors/asset/intern/asset_angelo_drag.cc
source/blender/editors/space_node/node_add.cc
source/blender/editors/space_node/space_node.cc
source/blender/modifiers/intern/MOD_subsurf.cc
source/blender/modifiers/intern/MOD_flesh.cc
source/blender/editors/space_api/angelo_studio_drop.cc
source/blender/editors/render/render_region.cc
source/blender/render/intern/angelo_region_render.cc
source/blender/blenkernel/intern/mesh_remesh_voxel_estimate.cc
source/blender/blenloader/intern/writefile.cc
source/blender/editors/object/object_remesh.cc
source/blender/editors/object/object_retopology.cc
source/blender/editors/mesh/editmesh_bevel_edit.cc
source/blender/editors/mesh/editmesh_bevel_edit_modal.cc
source/blender/editors/mesh/editmesh_bevel_edit_run.cc
source/blender/editors/mesh/editmesh_bevel_edit_select.cc
source/blender/editors/undo/angelo_undo.cc
source/blender/editors/space_sequencer/sequencer_edit.cc
source/blender/editors/interface/templates/interface_template_id.cc
source/blender/makesrna/intern/rna_constraint.cc
source/blender/editors/uvedit/uvedit_inspect_ops.cc
source/blender/blenkernel/intern/blendfile_link_append.cc
source/blender/blenkernel/intern/collection.cc
source/blender/editors/object/object_add.cc
source/blender/editors/object/object_edit.cc
source/blender/editors/object/object_relations.cc
source/blender/editors/physics/rigidbody_constraint.cc
source/blender/editors/space_outliner/outliner_collections.cc
source/blender/makesrna/intern/rna_collection.cc
""".split())

def _release_notes_msgids(root=ROOT):
    """The bundled release's own lines (What's New and the update notice translate them when drawn)."""
    import json
    origin = "scripts/addons_core/angelo_agent/assets/release_notes.json"
    try:
        releases = json.loads((Path(root) / origin).read_text(encoding="utf-8"))["releases"]
    except (OSError, ValueError, KeyError):
        return ()
    lines = []
    for release in releases:
        lines += [release["summary"], *release["highlights"]]
        for section in release["sections"]:
            lines += [section["heading"], *section["items"]]
    return tuple(("", line, origin) for line in dict.fromkeys(lines) if line)


# Platform-switched text tables bound to Blender RNA at import/registration time:
# (path relative to scripts/addons_core, record constructor name, receiver expressions in RNA classes).
# Any single-platform RNA dump sees only the running OS's variant; ``platform_rna_msgids`` expands every
# registered class attribute and property referencing these tables across every OS variant under its RNA context.
PLATFORM_TEXT_TABLES = (
    ("angelo_agent/key_store.py", "StoreText", ("saved_keys_ui.TEXT", "key_store.store_text()")),
)


def _class_text_module():
    """Load sibling ``class_text`` whether ``sources`` is imported as a package member or standalone by file path."""
    try:
        from . import class_text
        return class_text
    except ImportError:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_i18n_class_text", Path(__file__).with_name("class_text.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


def _platform_inputs(root=ROOT):
    class_text = _class_text_module()
    root = Path(root)
    tables = {}
    for rel_path, constructor, receivers in PLATFORM_TEXT_TABLES:
        path = root / "scripts/addons_core" / rel_path
        if not path.exists():
            continue
        records = class_text.table_records(path.read_text(encoding="utf-8"), constructor)
        for receiver in receivers:
            tables[receiver] = records
    addon_dir = root / "scripts/addons_core/angelo_agent"
    addon_sources = {"angelo_agent/" + path.name: path.read_text(encoding="utf-8")
                     for path in sorted(addon_dir.glob("*.py"))}
    return class_text, addon_sources, tables


def platform_rna_msgids(root=ROOT):
    """``((ctxt, msgid, origin), ...)`` for every platform variant of every platform-chosen RNA label/property."""
    class_text, addon_sources, tables = _platform_inputs(root)
    return tuple(class_text.platform_messages(addon_sources, tables))


def platform_rna_attributes(root=ROOT):
    """``{(origin_file, owner, attr)}`` covered by ``platform_rna_msgids(root)``."""
    class_text, addon_sources, tables = _platform_inputs(root)
    return class_text.covered_attributes(addon_sources, tables)


# Text Angelo adds to Blender's own RNA from C++ (dynamic enum items, renamed operators): (context, msgid, origin).
# The RNA dump records these under Blender's class names, so they are listed here and checked by the native suite.
STATIC_EXTRA_MSGIDS = (
    # The shared document gate's refusal (a header the C++ extraction does not read) and two reports a handler that
    # removes what an operation resumes in leaves (object_bake_api.cc and anim_asset_ops.cc are not in CPP_FILES).
    ("", "Angelo can't replace the open file from code that a running job, timer or scene update runs. Try again "
         "once that code has finished.", "source/blender/blenkernel/BKE_angelo_document_replacement.hh"),
    ("", "The bake was cancelled: a handler removed its object or scene",
     "source/blender/editors/object/object_bake_api.cc"),
    ("", "A handler removed the new pose asset", "source/blender/editors/animation/anim_asset_ops.cc"),
    # Window/Area/Region.session_uid's description (BKE_angelo_ui_session_uid.hh): Angelo's RNA on Blender's structs,
    # whose paths do not name Angelo, so the RNA dump's ownership test does not see it. Its name, "Session UID", is
    # Blender's own (ID.session_uid) and in Blender's catalogues.
    ("", "A number for this window, area or region that is never 0 and never given to another one in this session, "
         "unlike its address (not saved in files)", "source/blender/makesrna/intern/rna_screen.cc"),
    ("", "A number for this window, area or region that is never 0 and never given to another one in this session, "
         "unlike its address (not saved in files)", "source/blender/makesrna/intern/rna_wm.cc"),
    # Operator/Space/Modifier.session_uid's description (BKE_angelo_struct_lifetime.hh), likewise.
    ("", "A number for this operator, editor or modifier that is never 0 and never given to another one in this "
         "session, unlike its address (not saved in files)", "source/blender/makesrna/intern/rna_wm.cc"),
    ("", "A number for this operator, editor or modifier that is never 0 and never given to another one in this "
         "session, unlike its address (not saved in files)", "source/blender/makesrna/intern/rna_space.cc"),
    ("", "A number for this operator, editor or modifier that is never 0 and never given to another one in this "
         "session, unlike its address (not saved in files)", "source/blender/makesrna/intern/rna_modifier.cc"),
    # Property.is_python_callback (rna_rna.cc): Angelo's RNA on Blender's struct, likewise; its name too.
    ("", "Python Callback", "source/blender/makesrna/intern/rna_rna.cc"),
    ("", "Reading this property runs Python code (a getter, a transform of its value or dynamic enum items it was defined with)",
     "source/blender/makesrna/intern/rna_rna.cc"),
    # Struct.is_runtime (rna_rna.cc), likewise; its name, "Runtime", is Blender's own (Property.is_runtime).
    ("", "Struct type was defined at run time (a registered class), not compiled in",
     "source/blender/makesrna/intern/rna_rna.cc"),
    # Animation layers (doc/angelo/animation_layers.rst): ActionLayer's influence and mix mode (upstream's text,
    # enabled by Angelo), mute and solo, and ActionLayers.active, shown in the Animation Layers panel.
    ("", "Mix Mode", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "How animation of this layer is blended into the lower layers", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "How much of this layer is used when blending into the lower layers", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "Channels in this layer override the same channels from underlying layers", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "Channels in this layer are added to underlying layers as sequential operations", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "Channels in this layer are added to underlying layers on a per-channel basis", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "Channels in this layer are subtracted to underlying layers on a per-channel basis", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "Channels in this layer are multiplied with underlying layers on a per-channel basis", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "Leave this layer out of the animation", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "While any layer is soloed, only soloed layers are part of the animation", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "Active Layer", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "The layer keys go into and the animation editors show", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "Active Layer Index", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "Index of the active layer", "source/blender/makesrna/intern/rna_action.cc"),
    # The layer functions' refusal of a linked or overridden Action (BKE_reportf translates its format).
    ("", "Action \"%s\" is linked or overridden, so its layers cannot change here",
     "source/blender/makesrna/intern/rna_action.cc"),
    # The layer functions' other refusals and the merge's (reports; layer_merge_down translates each template before
    # filling its named fields).
    ("", "This slot does not belong to this Action", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "This layer does not belong to this Action", "source/blender/makesrna/intern/rna_action.cc"),
    ("", "The layer is not in this Action", "source/blender/animrig/intern/action_layers.cc"),
    ("", "The frame range runs from its start to its end, with a step above zero", "source/blender/animrig/intern/action_layers.cc"),
    ("", "The frame range has too many samples; use a larger step or a shorter range", "source/blender/animrig/intern/action_layers.cc"),
    ("", "Slot \"{slot}\" has no user to merge its channels on", "source/blender/animrig/intern/action_layers.cc"),
    ("", "\"{path}\" in the layer below is baked to samples; convert it to keys first", "source/blender/animrig/intern/action_layers.cc"),
    ("", "\"{path}\" does not resolve on {name}, so its keys would be lost; fix or remove the curve first", "source/blender/animrig/intern/action_layers.cc"),
    ("", "\"{path}\" at frame {frame} has no value in the layer below that plays the same (its mix mode cannot reach it); merge into a layer with another mix mode", "source/blender/animrig/intern/action_layers.cc"),
    ("", "\"{path}\"[{index}] is muted in the layer being merged, so its keys would be lost; unmute or remove it first",
     "source/blender/animrig/intern/action_layers.cc"),
    ("", "This layer has no influence, so merging it would only delete its keys: raise its influence first, or remove "
         "it", "source/blender/animrig/intern/action_layers.cc"),
    # Merge All's refusals (layer_flatten): the panel's own words for them, shared.
    ("", "Clear solo first, so that every playing layer is merged", "source/blender/animrig/intern/action_layers.cc"),
    ("", "Only one layer plays, so there is nothing to merge", "source/blender/animrig/intern/action_layers.cc"),
    ("", "A playing layer has no influence, so nothing merged into it would play: raise it or mute it",
     "source/blender/animrig/intern/action_layers.cc"),
    ("", "\"{path}\"[{index}] in the layer below is muted or locked; unmute or unlock it first", "source/blender/animrig/intern/action_layers.cc"),
    ("", "\"{path}\"[{index}] plays {value} at frame {frame}, which its curve cannot hold (it keeps whole numbers), so "
         "merging would change it; nothing was merged", "source/blender/animrig/intern/action_layers.cc"),
    ("", "This pose asset has more than one layer, or none, so it cannot be modified",
     "source/blender/editors/animation/anim_asset_ops.cc"),
    # The Sky Texture node's star (rna_nodetree.cc, sky_atmosphere.rst): Angelo's properties on a Blender node,
    # which the extraction does not keep. "Limb Darkening" is the Sky and Sun operator's label too.
    ("", "Sun Temperature", "source/blender/makesrna/intern/rna_nodetree.cc"),
    ("", "Colour temperature of the star lighting the sky; 5772 K is the Sun. The sky and the disc take its "
         "spectrum at the Sun's brightness", "source/blender/makesrna/intern/rna_nodetree.cc"),
    ("", "Limb Darkening", "source/blender/makesrna/intern/rna_nodetree.cc"),
    ("", "How much darker the disc's edge is than its centre (linear law; the Sun's is 0.6), at the same light "
         "from the disc", "source/blender/makesrna/intern/rna_nodetree.cc"),
    # The rigging operators' enum item "FK": Blender's catalogue has "IK" but not "FK", and the app's extraction
    # does not keep a two-letter item name (test_native_translation_class_text).
    ("", "FK", "angelo_agent/ik_controls.py"),
    # Decimal mark and hidden EnumProperty name kept in the template across extract_pot runs.
    ("Decimal separator", ".", "angelo_agent/ui_formats.py"),
    ("", "Preferences Section", "angelo_agent/preferences_ui.py"),
    ("", "FK", "angelo_agent/rigging_ops.py"),
    ("Operator", "Before Asset Import", "source/blender/editors/undo/angelo_undo.cc"),
    # Engine link Open binding: the checked file's identity (readfile.cc) and the FBX texture folder (fbx_import.cc).
    ("", "Cannot read file \"%s\": it is not the file that was checked",
     "source/blender/blenloader/intern/readfile.cc"),
    ("", "The FBX texture folder changed since Angelo checked it; nothing was imported",
     "source/blender/io/fbx/importer/fbx_import.cc"),
    # Bake: an object whose world matrix has no inverse (object_bake_api.cc, angelo_bake_matrix_invertible).
    ("", "\"%s\" has a zero or invalid scale on some axis, so the bake can't use its transform; correct its scale and bake again",
     "source/blender/editors/object/object_bake_api.cc"),
    ("", "\"%s\" has a zero or invalid scale on some axis as the render evaluates it, so the bake can't use its transform. The bake's images were already cleared and Undo doesn't restore them: reload them from their files, or correct the scale and bake again",
     "source/blender/editors/object/object_bake_api.cc"),
    # File > Import > FBX's bone orientation (io_fbx_ops.cc): Angelo's option, not in Blender's catalogues.
    ("", "Bone Orientation", "source/blender/editors/io/io_fbx_ops.cc"),
    ("", "Which way imported bones point; skinning, pose and animation are the same either way",
     "source/blender/editors/io/io_fbx_ops.cc"),
    ("", "Point at Children", "source/blender/editors/io/io_fbx_ops.cc"),
    ("", "Turn each bone to point at its children (FBX joints from Maya, 3ds Max, MotionBuilder and game engines "
         "point along X or Z); the pose and animation are unchanged", "source/blender/editors/io/io_fbx_ops.cc"),
    ("", "Joint Y Axis", "source/blender/editors/io/io_fbx_ops.cc"),
    ("", "Point every bone along its joint's Y axis, as written in the file (right for files from Blender's FBX "
         "exporter)",
     "source/blender/editors/io/io_fbx_ops.cc"),
    # io_scene_fbx's Takes by Action Slot (the FBX exporter's option).
    ("", "Takes by Action Slot", "scripts/addons_core/io_scene_fbx/__init__.py"),
    ("", "With All Actions, write one take per action with every object that has a slot in it, and never write an "
         "action onto an object it was not made for (game engines list each take as one clip)",
     "scripts/addons_core/io_scene_fbx/__init__.py"),
    ("Operator", "Import Asset", "source/blender/editors/undo/angelo_undo.cc"),
    # The FBX importers' reports Angelo added (fbx_io.rst, "Import"): native (BKE_report translates them) and Python.
    ("", "FBX hierarchy exceeds the import depth limit", "source/blender/io/fbx/importer/fbx_import.cc"),
    ("", "FBX file contains no importable objects", "source/blender/io/fbx/importer/fbx_import.cc"),
    ("", "Invalid FBX frame rate. Using the scene frame rate.", "source/blender/io/fbx/importer/fbx_import.cc"),
    ("", "FBX Import: Cannot import file '%s'", "scripts/addons_core/io_scene_fbx/import_fbx.py"),
    ("", "FBX Import: Cannot import file '%s': '%s'", "source/blender/io/fbx/importer/fbx_import.cc"),
    ("", "FBX embedded texture is too large to pack", "source/blender/io/fbx/importer/fbx_import_material.cc"),
    ("", "FBX used a fallback orientation for unusable bone transforms",
     "source/blender/io/fbx/importer/fbx_import_armature.cc"),
    ("", "FBX kept the bind pose for unusable bone poses", "source/blender/io/fbx/importer/fbx_import_armature.cc"),
    ("", "FBX adjusted unusable animation samples", "source/blender/io/fbx/importer/fbx_import_anim.cc"),
    # The Python FBX importer's open failure, worded as the native importer's (a basename, no OS error text).
    ("", "FBX Import: Cannot open file '%s'", "scripts/addons_core/io_scene_fbx/import_fbx.py"),
    ("", "AI", "source/blender/makesrna/intern/rna_screen.cc"),
    ("", "Coding Agent", "source/blender/makesrna/intern/rna_screen.cc"),
    ("", "Native coding-agent chat with approved Angelo tools", "source/blender/makesrna/intern/rna_screen.cc"),
    ("", "Media Studio", "source/blender/makesrna/intern/rna_screen.cc"),
    ("", "Image and 3D generation with a local media library", "source/blender/makesrna/intern/rna_screen.cc"),
    # FleshModifier (doc/angelo/flesh.rst), 2.2.0; "Bulge", "Smooth" and "Strength" are Blender's own words. "Softness",
    # "Vertex Group", "Invert" and its tooltip are too, but Blender's catalogue lacks them in some shipped languages
    # (German, Hindi, Indonesian, Dutch, Thai): Angelo's entries carry Blender's translation where it has one.
    ("", "To bake the posed flesh, use Object > Convert > Mesh", "source/blender/modifiers/intern/MOD_flesh.cc"),
    ("", "Flesh is not first in the stack: bake the posed flesh with Object > Convert > Mesh",
     "source/blender/editors/object/object_modifier.cc"),
    ("", "Colliders press only on a body in the scene: make the instance real or use a library override",
     "source/blender/modifiers/intern/MOD_flesh.cc"),
    ("", "Softness", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Vertex Group", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Invert", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Invert vertex group influence", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Flesh", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Flesh that swells at bending joints and gives way around objects pressing into it",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Flesh Modifier", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Flesh that swells at bending joints and gives way around objects pressing into it, from the pose alone",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Colliders", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Objects in this collection press into the flesh", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Where the flesh is soft (weight 1) or firm (weight 0)", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Joint Bulge", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "How much compressed flesh at a bending joint swells, on top of Strength",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Joint Tighten", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "How much stretched skin over a bending joint pulls in", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Crease Contact", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "A folding crease's two sides meet flat instead of crossing",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "How much of the flesh a collider pushes aside rises around the contact (at 1, about as much as it pushes "
         "aside)", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Bulge Radius", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "How far the bulge spreads around a contact, in multiples of the body's radius there",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "How far around a contact the surface dips with it", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Passes that even out how compressed each point is before it swells",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "How strongly the flesh squashes at joints and gives way around contacts (0 only keeps it out of the "
         "colliders)", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Collider Influence", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "How much the colliders shape the flesh around a contact: the dip and the bulge ring (0 only keeps it out "
         "of them)", "source/blender/makesrna/intern/rna_modifier.cc"),
    # SubsurfModifier.gpu_subdivision_status (Blender #58191); "GPU" and "Split Normals" are Blender's own.
    ("", "GPU Subdivision Status", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Whether the viewport subdivides this modifier on the GPU, or why not, as of the active view layer's last "
         "evaluation. A hidden object keeps the status of its last evaluation",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Not Evaluated", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "The viewport has not evaluated this modifier: it is disabled or its level is 0",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "The viewport subdivides it on the GPU", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Preference Off", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Subdivided on the CPU because GPU Subdivision is off in the Viewport preferences",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "No GPU", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Subdivided on the CPU because no GPU is in use, as in background mode",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Unsupported GPU", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Subdivided on the CPU because this GPU does not support GPU subdivision",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Not Last", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Subdivided on the CPU because another enabled modifier comes after it, and GPU subdivision needs it to be "
         "the last one", "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "Subdivided on the CPU because its input has sharp edges, both smooth and flat faces, or custom normals",
     "source/blender/makesrna/intern/rna_modifier.cc"),
    ("", "AI Providers", "source/blender/makesrna/intern/rna_userdef.cc"),
    ("", "Connect AI subscriptions and API keys for the native scene agent",
     "source/blender/makesrna/intern/rna_userdef.cc"),
    ("Operator", "About Angelo", "source/blender/windowmanager/intern/wm_splash_screen.cc"),
    ("", "Open a window with information about Angelo and its Blender base",
     "source/blender/windowmanager/intern/wm_splash_screen.cc"),
    ("Operator", "Quit Angelo", "source/blender/windowmanager/intern/wm_operators.cc"),
    ("", "Quit Angelo", "source/blender/windowmanager/intern/wm_operators.cc"),
    # The 3D viewport's Select Through toggle (SpaceView3D.use_select_through, Blender #73479).
    ("", "Select Through", "source/blender/makesrna/intern/rna_space.cc"),
    ("", "Box, lasso and circle selection also select elements hidden behind others, as in X-ray, while the "
         "display stays solid. Click selection still picks what is visible", "source/blender/makesrna/intern/rna_space.cc"),
    # Bake Auto Smooth, beside Shade Auto Smooth in the Object menu (Blender #153195).
    ("Operator", "Bake Auto Smooth", "source/blender/editors/object/object_shade_bake.cc"),
    ("", "Write the Smooth by Angle result into the selected objects' meshes and remove the modifier from every "
         "object that uses them, so a mesh shared by many objects is evaluated once. The angle no longer updates "
         "when the mesh is edited", "source/blender/editors/object/object_shade_bake.cc"),
    # Retopology (object.retopology, Properties > Mesh > Remesh): its operator name and options; the option names
    # Blender already translates (Faces, Symmetry, Smooth Normals...) are left to its catalogue.
    ("Operator", "Retopology", "source/blender/editors/object/object_retopology.cc"),
    ("", "Make clean quad topology that follows the shape of the active mesh, its sharp edges and the "
     "edges marked Sharp, Seam or Crease. Works on scanned and generated meshes with holes, loose "
     "parts or broken faces", "source/blender/editors/object/object_retopology.cc"),
    ("", "Approximate number of faces of the result (both sides of a symmetric result together)", "source/blender/editors/object/object_retopology.cc"),
    ("", "Make the result exactly symmetric across the mesh's symmetry axes (Mesh > Symmetry)", "source/blender/editors/object/object_retopology.cc"),
    ("", "Mirror planes through the object's origin when not using the mesh's own symmetry", "source/blender/editors/object/object_retopology.cc"),
    ("", "Sharp Angle", "source/blender/editors/object/object_retopology.cc"),
    ("", "Edges where faces meet at more than this angle become edges of the result; 0 follows only marked "
     "edges", "source/blender/editors/object/object_retopology.cc"),
    ("", "Follow Marked Edges", "source/blender/editors/object/object_retopology.cc"),
    ("", "Keep the edges marked Sharp, Seam or Crease as edges of the result", "source/blender/editors/object/object_retopology.cc"),
    ("", "Follow Curvature", "source/blender/editors/object/object_retopology.cc"),
    ("", "How strongly the flow follows the directions the surface curves in (0 for the smoothest flow)", "source/blender/editors/object/object_retopology.cc"),
    ("", "Only Quads", "source/blender/editors/object/object_retopology.cc"),
    ("", "Make every face a quad", "source/blender/editors/object/object_retopology.cc"),
    ("", "Carry vertex groups and other attributes over to the result from the nearest surface", "source/blender/editors/object/object_retopology.cc"),
    ("", "Shade the result smooth", "source/blender/editors/object/object_retopology.cc"),
    ("", "Put the result in a new object and leave the active mesh unchanged", "source/blender/editors/object/object_retopology.cc"),
    # Edit Bevels (mesh.bevel_edit, mesh.select_bevels; doc/angelo/bevel_edit.rst): operator names and options; the
    # option names Blender already translates (Width, Segments, Profile, Mark Sharp...) are left to its catalogue.
    ("Operator", "Edit Bevels", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Finish the current normal edit before using Edit Bevels", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("Operator", "Select Bevels", "source/blender/editors/mesh/editmesh_bevel_edit_select.cc"),
    ("", "Remove applied bevels back to sharp edges, or build them again with another width, segment count or profile (the bevels touching the selection, or all of them)", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Select the applied bevels (chamfers and fillets) touching the selection, or all of them when nothing is selected", "source/blender/editors/mesh/editmesh_bevel_edit_select.cc"),
    ("", "Build the bevels again with a new width, segment count or profile", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Collapse the bevels back to sharp edges", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Rebuild the bevels or remove them", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "New distance from the sharp edge to the bevel's sides, the same for every bevel; 0 keeps each bevel's own, times Width Scale", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Width Scale", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "When Width is 0: each bevel's own width times this, so narrow and wide bevels keep their proportions", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "New number of faces across; 0 keeps each bevel's own", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "New shape: 0.25 straight, 0.5 round, 1 square; -1 keeps each bevel's own", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Remove: mark the restored edges Sharp", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Rebuild: keep the new bevels from overlapping each other", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Rebuild: match the shading of the bevels to the faces they join", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Max Width", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Widest bevel to find, measured across; 0 finds any width", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Support Ratio", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "How many times wider than the bevel's faces the faces on both sides must reach, for it to count as a bevel", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Measure the bevels on a copy and record the results on the object", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Bevel the sharp edges that have no bevel yet (Angle), with the width, segments and profile given", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "Soften: edges whose faces meet at more than this angle get a bevel", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("", "In Object Mode, only the bevels touching the mesh's selection (Edit Mode always uses the selection)", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    # The action menu's names, in the Angelo context the property sets (RNA_def_property_translation_context).
    ("Angelo", "Action", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("Angelo", "Rebuild", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("Angelo", "Remove", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("Angelo", "Measure", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    ("Angelo", "Soften", "source/blender/editors/mesh/editmesh_bevel_edit.cc"),
    # Voxel Remesh's hidden size, set by its "too large" dialog (Blender #77868).
    ("", "Voxel size to use, written to the mesh first (0: the mesh's own)",
     "source/blender/editors/object/object_remesh.cc"),
    # Cycles' OptiX device: the error for Open Shading Language on an NVIDIA driver that cannot link its
    # pipeline (Blender #163420). Cycles reports its errors untranslated; the report and the Image Editor's
    # render line look this text up (test_native_cycles_optix_osl_driver keeps it equal to driver.cpp's).
    ("", "Open Shading Language cannot render on OptiX with the installed NVIDIA driver because of a driver bug. "
         "Update the NVIDIA driver to version 610 or newer, or use a 580 series driver",
     "intern/cycles/device/optix/driver.cpp"),
    # Cycles' bake: an object texels take their result from but that Cycles does not render, one sentence per
    # reason the object sync left it out (test_native_cycles_bake_device_error keeps them equal to session.cpp's).
    ("", "Cycles does not render this object, so nothing was baked from it: all of its Ray Visibility options under "
         "Visibility in Object Properties are off", "intern/cycles/blender/session.cpp"),
    ("", "Cycles does not render this object, so nothing was baked from it: it is not shown in renders (Show In "
         "under Visibility, or Show Instancer under Instancing, in Object Properties)",
     "intern/cycles/blender/session.cpp"),
    ("", "Cycles does not render this object, so nothing was baked from it: it has no surface Cycles can render",
     "intern/cycles/blender/session.cpp"),
    ("", "Cycles does not render this object, so nothing was baked from it", "intern/cycles/blender/session.cpp"),
    # object.bake's multi-pass bake (angelo_passes): request and destination refusals.
    ("", "A pass of the bake is not a type, its filters and an image: %s", "source/blender/editors/object/object_bake_api.cc"),
    ("", "Unknown bake pass filter: %s", "source/blender/editors/object/object_bake_api.cc"),
    ("", "A multi-pass bake bakes into images inside the file", "source/blender/editors/object/object_bake_api.cc"),
    ("", "A multi-pass bake takes no normal or UV pass", "source/blender/editors/object/object_bake_api.cc"),
    ("", "A pass's image of the multi-pass bake is missing or linked", "source/blender/editors/object/object_bake_api.cc"),
    ("", "A multi-pass bake bakes every material into one image", "source/blender/editors/object/object_bake_api.cc"),
    ("", "The pass image \"%s\" has no tile %d of the bake's size", "source/blender/editors/object/object_bake_api.cc"),
    ("", "Each pass of a multi-pass bake has an image of its own", "source/blender/editors/object/object_bake_api.cc"),
    ("", "The pass image \"%s\" is not an image of its own pixels", "source/blender/editors/object/object_bake_api.cc"),
    ("", "A bake result did not match the image it was baked for", "source/blender/render/intern/engine.cc"),
    ("", "Cycles delivered no result for some texels of the bake", "source/blender/render/intern/engine.cc"),
    ("", "\"%s\" has faces of a material slot the bake has no image for", "source/blender/editors/object/object_bake_api.cc"),
    ("", "A material of \"%s\" as it renders does not bake into the bake's image", "source/blender/editors/object/object_bake_api.cc"),
    ("", "\"%s\" renders with a material the bake did not prepare; bake it again", "source/blender/editors/object/object_bake_api.cc"),
    ("", "The view layer's Material Override renders in place of every material, so \"%s\" can't be baked there", "source/blender/editors/object/object_bake_api.cc"),
    ("", "Expected an original object and view layer, not an evaluated copy", "source/blender/makesrna/intern/rna_layer.cc"),
    ("", "Cycles could not read a bake's result back; nothing was baked", "intern/cycles/blender/output_driver.cpp"),
    ("", "Cycles left tiles of the bake unrendered; nothing was baked", "intern/cycles/blender/session.cpp"),
    ("", "The scene's sample range leaves the bake no samples; nothing was baked", "intern/cycles/blender/session.cpp"),
    ("", "The node's unique identifier in its node tree", "source/blender/makesrna/intern/rna_nodetree.cc"),
    ("", "The pass image \"%s\" is not a float image with the first pass image's tiles and sizes",
     "source/blender/editors/object/object_bake_api.cc"),
    ("", "The first pass image \"%s\" is not the active image of every material of \"%s\"",
     "source/blender/editors/object/object_bake_api.cc"),
    ("", "A multi-pass bake bakes onto one object", "source/blender/editors/object/object_bake_api.cc"),
    ("", "A multi-pass bake's first pass is a bake pass", "source/blender/editors/object/object_bake_api.cc"),
    ("", "The evaluated materials do not bake into the first pass image \"%s\"",
     "source/blender/editors/object/object_bake_api.cc"),
    # Blender's bundled glTF importer: the warning for a file with morph targets imported unwelded (its
    # UNWELDED_MORPH_TARGETS, which test_native_gltf_morph keeps equal to this copy).
    ("", "This file has morph targets (shape keys) and Merge Vertices is off: its seams will shade apart when the "
         "shape keys move, because split seam vertices stay split and glTF morph normals are not kept. Import with "
         "Merge Vertices on (merge_vertices=True) to weld them", "io_scene_gltf2/__init__.py"),
    # The person's glTF import welds files with morph targets (its option, on in File > Import and a drop).
    ("", "Weld Shape Key Seams", "io_scene_gltf2/__init__.py"),
    ("", "Merge Vertices for a file with morph targets (shape keys), so its seams do not shade apart when a shape key "
         "moves. UVs, colors and hard edges are kept. Files without morph targets are not changed",
     "io_scene_gltf2/__init__.py"),
    # Blender's own text that names the running app, reworded to Angelo (doc/angelo/localization.rst, "The
    # running app is Angelo"). Blender's catalogues translate only the old wording, so Angelo's catalogue does.
    ('', 'Path to the library .blend file. WARNING: Typically, this value should be considered read-only, changing this path without proper processing afterwards can leave Angelo data in an invalid state',
     'source/blender/makesrna/intern/rna_ID.cc'),
    ('', 'The OpenColorIO configuration bundled with Angelo',
     'source/blender/makesrna/intern/rna_main.cc'),
    ('', 'On startup, automatically re-open the project that was last open when Angelo was closed',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Disabled, Angelo was compiled without SPZ I/O',
     'source/blender/nodes/geometry/nodes/node_geo_import_spz.cc'),
    ('', 'Get active/selected colors from current Angelo theme',
     'scripts/addons_core/rigify/ui.py'),
    ('', "Set the color palette to match Angelo's active theme for selected and active bones",
     'scripts/addons_core/rigify/ui.py'),
    ('', 'Angelo was compiled without a viewport denoiser',
     'intern/cycles/blender/addon/properties.py'),
    # Cycles' denoisers, findable on every GPU vendor (doc/angelo/render_engines.rst, "Denoisers on every GPU").
    ('', 'Use the OpenImageDenoise AI denoiser. It runs on the CPU and on the GPU with supported AMD, Apple, Intel '
         'and NVIDIA graphics', 'intern/cycles/blender/addon/properties.py'),
    ('', 'Use NVIDIA DLSS Ray Reconstruction on NVIDIA RTX graphics. It denoises and upscales the Rendered viewport '
         'only; final renders use OpenImageDenoise or OptiX', 'intern/cycles/blender/addon/properties.py'),
    ('', 'A GPU here can denoise. Choose it in Preferences > System > Cycles Render Devices.',
     'intern/cycles/blender/addon/ui.py'),
    ('', 'No GPU here supports OpenImageDenoise, so it denoises on the CPU.', 'intern/cycles/blender/addon/ui.py'),
    # Cycles renders like Blender by default; the denoiser-coupled early stop is opt-in (doc/angelo/render_engines.rst,
    # "Cycles renders like Blender").
    ('', 'Stop Sooner When Denoising', 'intern/cycles/blender/addon/properties.py'),
    ('', 'Final renders with denoising and an automatic Min Samples can stop adaptive sampling sooner and leave '
         'more noise to the denoiser. Faster when they do, at the cost of a little fine detail. Off samples exactly as '
         'the Noise Threshold and Min Samples say', 'intern/cycles/blender/addon/properties.py'),
    ('', "List all repositories stored in Angelo's preferences.",
     'scripts/addons_core/bl_pkg/bl_extension_cli.py'),
    ('', 'Angelo was launched in offline mode, which cannot be changed at runtime',
     'scripts/addons_core/bl_pkg/bl_extension_ops.py'),
    ('', 'Launch Angelo without --offline-mode',
     'scripts/addons_core/bl_pkg/bl_extension_ops.py'),
    ('', 'Online access required to install or update. Launch Angelo without --offline-mode',
     'scripts/addons_core/bl_pkg/bl_extension_ops.py'),
    ('', 'Warning! Before unlocking, ensure another instance of Angelo is not running.',
     'scripts/addons_core/bl_pkg/bl_extension_ops.py'),
    ('', 'Import custom normals, if available (otherwise Angelo will recompute them)',
     'scripts/addons_core/io_scene_fbx/__init__.py'),
    ('', "Allows managing UI translations directly from Angelo (update main .po files, update scripts' translations, etc.)",
     'scripts/addons_core/ui_translate/__init__.py'),
    ('', 'Angelo sub-process exited with error code {:d}',
     'scripts/startup/bl_operators/assets.py'),
    ('', 'Image editor could not be launched, ensure that the path in User Preferences > File is valid, and Angelo has rights to launch it',
     'scripts/startup/bl_operators/image.py'),
    ('', 'Force reload the image if it is already opened elsewhere in Angelo',
     'scripts/startup/bl_operators/image_as_planes.py'),
    ('', 'Downloading asset previews requires Python, and this Angelo is built without',
     'source/blender/asset_system/intern/library_types/remote_library.cc'),
    ('', 'Downloading assets requires Python, and this Angelo is built without',
     'source/blender/asset_system/intern/library_types/remote_library.cc'),
    ('', 'Angelo is compiled without motion tracking library',
     'source/blender/blenkernel/intern/tracking_solver.cc'),
    ('', 'Log the channel list info in the terminal. This operator is only available in debug builds of Angelo',
     'source/blender/editors/animation/anim_ops.cc'),
    ('', "Press 'Enter' to sample outside of an Angelo window",
     'source/blender/editors/interface/eyedroppers/eyedropper_color.cc'),
    ('', 'Sample a color from the Angelo window to store in a property',
     'source/blender/editors/interface/eyedroppers/eyedropper_color.cc'),
    ('', 'Sample a color from the Angelo Window and create Grease Pencil material',
     'source/blender/editors/interface/eyedroppers/eyedropper_grease_pencil_color.cc'),
    ('', 'This file is managed by the Angelo asset system and cannot be overridden',
     'source/blender/editors/interface/templates/interface_template_status.cc'),
    ('', 'Enable this to run the export in the background, disable to block Angelo while exporting. This option is deprecated; EXECUTE this operator to run in the foreground, and INVOKE it to run as a background job',
     'source/blender/editors/io/io_alembic.cc'),
    ('', 'Enable this to run the import in the background, disable to block Angelo while importing. This option is deprecated; EXECUTE this operator to run in the foreground, and INVOKE it to run as a background job',
     'source/blender/editors/io/io_alembic.cc'),
    ('', 'Import custom normals, if available (otherwise Angelo will compute them)',
     'source/blender/editors/io/io_fbx_ops.cc'),
    ('', 'Run the export as a background job instead of blocking Angelo while exporting',
     'source/blender/editors/io/io_usd.cc'),
    ('', 'Capture a picture of the whole Angelo window',
     'source/blender/editors/screen/screendump.cc'),
    ('', 'Create a new image file without modifying the current image in Angelo',
     'source/blender/editors/space_image/image_ops.cc'),
    ('', 'Update the display of reports in Angelo UI (internal use)',
     'source/blender/editors/space_info/info_ops.cc'),
    ('', "Add images as individual strips, unless their filenames match Angelo's numbered sequence pattern, in which case they are grouped into a single image sequence",
     'source/blender/editors/space_sequencer/sequencer_add.cc'),
    ('', "Import all selected images as a single image sequence. The sequence of images does not have to match Angelo's numbered sequence pattern, so placeholders cannot be inferred",
     'source/blender/editors/space_sequencer/sequencer_add.cc'),
    ('', 'File Deleted Outside Angelo',
     'source/blender/editors/space_text/text_ops.cc'),
    ('', 'File Modified Outside Angelo',
     'source/blender/editors/space_text/text_ops.cc'),
    ('', 'File Modified Outside and Inside Angelo',
     'source/blender/editors/space_text/text_ops.cc'),
    ('', 'True if this preview icon has been modified by py script, and is no more auto-generated by Angelo',
     'source/blender/makesrna/intern/rna_ID.cc'),
    ('', 'True if this preview image has been modified by py script, and is no more auto-generated by Angelo',
     'source/blender/makesrna/intern/rna_ID.cc'),
    ('', 'Name of the new collection. Angelo will ensure it is unique within the collections of the Armature.',
     'source/blender/makesrna/intern/rna_armature.cc'),
    ('', 'Assets and catalogs in this library can be edited from the current Angelo instance',
     'source/blender/makesrna/intern/rna_asset.cc'),
    ('', "Identifier for the asset's catalog, used by Angelo to look up the asset's catalog path. Must be a UUID according to RFC4122.",
     'source/blender/makesrna/intern/rna_asset.cc'),
    ('', 'Show basic building blocks and utilities coming with Angelo',
     'source/blender/makesrna/intern/rna_asset.cc'),
    ('', 'Show the assets currently available in this Angelo session',
     'source/blender/makesrna/intern/rna_asset.cc'),
    ('', 'The attribute is meant for internal use by Angelo',
     'source/blender/makesrna/intern/rna_attribute.cc'),
    ('', 'Multiply color by alpha (recommended for Angelo input)',
     'source/blender/makesrna/intern/rna_dynamicpaint.cc'),
    ('', 'Generate and export Mantaflow script from current domain settings during bake. This is only needed if you plan to analyze the cache (e.g. view grids, velocity vectors, particles) in Mantaflow directly (outside of Angelo) after baking the simulation.',
     'source/blender/makesrna/intern/rna_fluid.cc'),
    ('', 'Object space normal mapping, compatible with Angelo render baking',
     'source/blender/makesrna/intern/rna_nodetree.cc'),
    ('', 'World space normal mapping, compatible with Angelo render baking',
     'source/blender/makesrna/intern/rna_nodetree.cc'),
    ('', 'The temp directory used by Angelo',
     'source/blender/makesrna/intern/rna_render.cc'),
        ('', 'Angelo compiled without Audaspace support',
     'source/blender/makesrna/intern/rna_sequencer_api.cc'),
    ('', 'Angelo preferences space data',
     'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Allow Angelo to access the internet. Add-ons that follow this setting will only connect to the internet if enabled. However, Angelo cannot prevent third-party add-ons from violating this rule.',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Allow Angelo to check for updates upon launch',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Auto detect best GPU for running Angelo',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Compilation method used for compiling shaders in parallel. Subprocess requires a lot more RAM for each worker but might compile shaders faster on some systems. Requires restarting Angelo for changes to take effect. (OpenGL only)',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'GPU backend to use (requires restarting Angelo for changes to take effect)',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Make this Angelo version open blend files for all users. Requires elevated privileges.',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Number of shader compilation threads or subprocesses, clamped at the max threads supported by the CPU (requires restarting Angelo for changes to take effect). A higher number increases the RAM usage while reducing compilation time. A value of 0 will use automatic configuration. (OpenGL only)',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Preferred device to select during detection (requires restarting Angelo for changes to take effect)',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Raw input pressure value that is interpreted as 100% by Angelo',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Select the tablet API to use for pressure sensitivity (may require restarting Angelo for changes to take effect)',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Settings for interacting with Angelo data',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Show Angelo memory usage',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Show Angelo version string',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Size multiplier to use when displaying custom user interface elements, so that they are scaled correctly on screens with different DPI. This value is based on operating system DPI settings and Angelo display scale.',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Suggested line thickness and point size in pixels, for add-ons displaying custom user interface elements, based on operating system settings and Angelo UI scale',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Theme settings for the Angelo Preferences',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', 'Disabled, Angelo was compiled without OpenVDB',
     'source/blender/nodes/geometry/node_geometry_util.cc'),
    ('', 'Disabled, Angelo was compiled without Bullet',
     'source/blender/nodes/geometry/nodes/node_geo_convex_hull.cc'),
    ('', 'Disabled, Angelo was compiled without OBJ I/O',
     'source/blender/nodes/geometry/nodes/node_geo_import_obj.cc'),
    ('', 'Disabled, Angelo was compiled without PLY I/O',
     'source/blender/nodes/geometry/nodes/node_geo_import_ply.cc'),
    ('', 'Disabled, Angelo was compiled without STL I/O',
     'source/blender/nodes/geometry/nodes/node_geo_import_stl.cc'),
    ('', 'Disabled, Angelo was compiled without OpenSubdiv',
     'source/blender/nodes/geometry/nodes/node_geo_mesh_subdivide.cc'),
    ('', 'Calculation using the MikkTSpace library, consistent with tangents used elsewhere in Angelo',
     'source/blender/nodes/geometry/nodes/node_geo_uv_tangent.cc'),
    ('', 'Angelo will start next time as it is now.',
     'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'Exit Angelo after saving',
     'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'Save the restored scene over "{}"?',
     'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'The snapshot from before the restore stays available.',
     'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'Save the restored scene from File > Save first',
     'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'This scene is a recovery copy, not your file: save it with File > Save As',
     'source/blender/windowmanager/intern/wm_files.cc'),
    # The dialog that asks before a quit or a close ends running work (wm_files.cc is not in CPP_FILES).
    ('', 'Quit Angelo?', 'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'Close this file?', 'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'Quitting ends:', 'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'Closing this file ends:', 'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'Recovered scene.blend',
     'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'Recovered scene (not your file)',
     'source/blender/windowmanager/intern/wm_window.cc'),
    ('', 'This file is managed by the Angelo asset system. It can only be saved as a new, regular file.',
     'source/blender/windowmanager/intern/wm_files.cc'),
    ('WindowManager', 'Angelo will now close.',
     'source/blender/windowmanager/intern/wm_platform_support.cc'),
    ('WindowManager', 'Newer graphics drivers might be available with better Angelo compatibility.',
     'source/blender/windowmanager/intern/wm_platform_support.cc'),
    ('WindowManager', 'Upgrading to the latest macOS version may improve Angelo support',
     'source/blender/windowmanager/intern/wm_platform_support.cc'),
    ('', 'Whether this Angelo installation is a sandboxed Microsoft Store version',
     'source/blender/makesrna/intern/rna_userdef.cc'),
    ('', "The name of a json file storing those settings (unfortunately, Angelo's system does not work here)",
     'scripts/addons_core/ui_translate/settings.py'),
    ('', 'Saving it with this version of Angelo (Blender %s) may cause loss of data.',
     'source/blender/windowmanager/intern/wm_files.cc'),
    ('', 'Keep the operator running with Angelo',
     'source/blender/makesrna/intern/rna_wm.cc'),
    ('', "Whether this window is currently active in Angelo's window manager",
     'source/blender/makesrna/intern/rna_wm.cc'),
    ('', 'Preserve all data layers in the mesh, like UV maps and vertex groups. By default Angelo only computes the subset of data layers needed for viewport display and rendering, for better performance.',
     'source/blender/makesrna/intern/rna_object_api.cc'),
    ('', 'Active repository lock held by this session, either wait until the operation is finished or restart Angelo',
     'scripts/addons_core/bl_pkg/bl_extension_ops.py'),
    # A fix taken from upstream main ahead of Blender 5.3.0 (upstream pick 19): Blender's catalogues have no
    # translation of its message yet, so Angelo's carries it until they do. Its fields are named (Angelo's change):
    # two unnamed "{}" swap in a right-to-left catalogue stored in visual order.
    ('', 'Stopped baking because frame {frame} could not be written to {folder}',
     'source/blender/editors/object/object_bake_simulation.cc'),
    # Instancing-cycle override warnings (interface_template_id.cc is not in CPP_FILES: its undo names are Blender's).
    ('', "Override '%s' is in no collection of the scene: it instances what shows them, a dependency cycle",
     'source/blender/editors/interface/templates/interface_template_id.cc'),
    ('', "Override '%s' is in no collection of the scene: it shows them, a dependency cycle",
     'source/blender/editors/interface/templates/interface_template_id.cc'),
    # The refusal of every GPU-drawn feature on a machine without a usable GPU (WM_gpu_unavailable_message).
    ('', 'This needs a graphics card (GPU), and none is usable on this computer',
     'source/blender/windowmanager/intern/wm_init_exit.cc'),
    # Camera autofocus (doc/angelo/camera_look.rst): CameraDOFSettings and Object fields Angelo adds to Blender's RNA,
    # and the Autofocus panel Blender's and Cycles' Depth of Field panels draw (bl_ui/properties_data_camera.py).
    ('', 'Autofocus', 'source/blender/makesrna/intern/rna_camera.cc'),
    ('', "Focus on the nearest surface under a point of the camera's frame, found again on every frame and render without keyframes", 'source/blender/makesrna/intern/rna_camera.cc'),
    ('', 'Autofocus Point', 'source/blender/makesrna/intern/rna_camera.cc'),
    ('', "Point of the frame whose surface is in focus, as an offset from the frame's centre in shares of its width and height (0, 0 is the centre)", 'source/blender/makesrna/intern/rna_camera.cc'),
    ('', 'Rack Time', 'source/blender/makesrna/intern/rna_camera.cc'),
    ('', 'Seconds the focus takes to cover most of a change in the keys Bake Autofocus writes (0 follows at once)', 'source/blender/makesrna/intern/rna_camera.cc'),
    ('', 'Focus Distance in Use', 'source/blender/makesrna/intern/rna_object.cc'),
    ('', "Camera objects: the distance in focus at the current frame, from autofocus, the focus object or the camera's focus distance (read autofocus from the evaluated object)", 'source/blender/makesrna/intern/rna_object.cc'),
    ('', 'Autofocus Found No Surface', 'source/blender/makesrna/intern/rna_object.cc'),
    ('', "Camera objects: autofocus found no surface under its frame point at the current frame, so the camera's focus distance is used", 'source/blender/makesrna/intern/rna_object.cc'),
    ('', 'Frame Point', 'scripts/startup/bl_ui/properties_data_camera.py'),
    ('', 'In Focus', 'scripts/startup/bl_ui/properties_data_camera.py'),
    ('', 'No surface under the point: Focus Distance is used', 'scripts/startup/bl_ui/properties_data_camera.py'),
    ('', 'This projection focuses on its view axis', 'scripts/startup/bl_ui/properties_data_camera.py'),
    ('', 'Rack time is applied when you Bake Autofocus', 'scripts/startup/bl_ui/properties_data_camera.py'),
    # UV inspection (doc/angelo/uv_inspect.rst): the UV editor's settings and counts (SpaceUVEditor), Select
    # Inspected (UV_OT_inspect_select) and the Overlays panel; Blender's catalogues translate Flipped, Type, Opacity.
    ('', 'Inspect UVs', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Mark faces whose UVs overlap, sit closer to another island than the padding, are mirrored, or leave their tile', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Overlapping', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Mark faces whose UVs cover part of another face (stacked islands aside)', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Too Close', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Mark faces closer to another island of their tile than the padding the texture size and mip levels need', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Mark faces whose UVs are mirrored', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Out of Bounds', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Mark islands outside their UDIM tile, or outside 0 to 1 when the image has no UDIM tiles', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Texture Size', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Texture width in pixels the padding is measured for', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Mip Levels', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Mip levels the padding must survive: islands closer than 2^(levels+1) texels are too close', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Inspect Opacity', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Opacity of the marked faces', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Inspected Faces', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Faces the overlay inspected', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Inspected Islands', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'UV islands the overlay found', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Stacked Islands', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Islands lying exactly on another (an intentional stack, never counted as overlapping)', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Overlapping Faces', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Faces whose UVs overlap other faces', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Too Close Faces', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Faces closer to another island than the padding', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Flipped Faces', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Faces whose UVs are mirrored', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Out of Bounds Faces', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Faces of islands outside their tile', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Overlapping Islands', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Islands with an overlapping face', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Too Close Islands', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Islands with a face closer to another island than the padding', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Flipped Islands', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Islands with a mirrored face', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Out of Bounds Islands', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Islands outside their tile', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'Inspection Current', 'source/blender/makesrna/intern/rna_space.cc'),
    ('', 'The counts match the UVs as they are (otherwise new ones are being made)', 'source/blender/makesrna/intern/rna_space.cc'),
    ('Operator', 'Select Inspected', 'source/blender/editors/uvedit/uvedit_inspect_ops.cc'),
    ('', 'Select faces whose UVs overlap, sit closer to another island than the padding, are mirrored, or leave their tile', 'source/blender/editors/uvedit/uvedit_inspect_ops.cc'),
    ('', 'Faces whose UVs cover part of another face', 'source/blender/editors/uvedit/uvedit_inspect_ops.cc'),
    ('', 'Faces closer to another island than the padding the texture size and mip levels need', 'source/blender/editors/uvedit/uvedit_inspect_ops.cc'),
    ('', 'Faces of islands outside their UDIM tile, or outside 0 to 1 without UDIM tiles', 'source/blender/editors/uvedit/uvedit_inspect_ops.cc'),
    ('', 'Which problems to select', 'source/blender/editors/uvedit/uvedit_inspect_ops.cc'),
    ('', "Texture width in pixels the padding is measured for (the editor's overlay setting when unset)", 'source/blender/editors/uvedit/uvedit_inspect_ops.cc'),
    ('', "Mip levels the padding must survive: islands closer than 2^(levels+1) texels are too close (the editor's overlay setting when unset)", 'source/blender/editors/uvedit/uvedit_inspect_ops.cc'),
    ('', 'Faces selected: %d', 'source/blender/editors/uvedit/uvedit_inspect_ops.cc'),
    ('', 'Inspection', 'scripts/startup/bl_ui/space_image.py'),
    ('', 'Gap: {pixels} px', 'scripts/startup/bl_ui/space_image.py'),
    ('', 'Islands: {islands}, stacked: {stacked}', 'scripts/startup/bl_ui/space_image.py'),
    ('', 'Islands: {islands}, stacked: {stacked} (updating)', 'scripts/startup/bl_ui/space_image.py'),
)


def extra_msgids(root=ROOT):
    """Extra RNA/C++, release-note and platform-variant messages read once from ``root``."""
    return STATIC_EXTRA_MSGIDS + _release_notes_msgids(root) + platform_rna_msgids(root)


EXTRA_MSGIDS = extra_msgids()

# The repository's own msgfmt (from a build) when set; otherwise gettext's.
MSGFMT = os.environ.get("ANGELO_MSGFMT", "")

# Blender's own UI scripts that Angelo edited (the AI Providers preferences panel, the renamed top-bar menu and the
# Help menu, the URL presets with the splash and About): their text is Blender's except what Blender's catalogues
# do not know.
SHARED_PYTHON_FILES = ("scripts/startup/bl_ui/space_userpref.py", "scripts/startup/bl_ui/space_topbar.py",
                       "scripts/startup/bl_operators/wm.py")
