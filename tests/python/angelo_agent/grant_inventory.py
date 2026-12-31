# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The grant inventory: every Angelo operator and every name a state file is written under, each judged and given a
reason (doc/angelo/grant_operators.rst, "Audit" and "Authority in C"). Standard library only, no Blender: the host test
(``test_native_grant_operators.InventoryTests``) reads the source with these scanners, and the in-app suite
(``test_blender_grant_inventory``) checks Blender's live operator registry and C's denied-operator list against the same
lists. Nothing grant-like may escape by being missing from a list, or by being made in a way a scanner cannot read.
"""

import ast
import functools
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
SOURCE = ROOT / "source/blender"

# ---- Inventory: nothing grant-like escapes by being missing from a list (doc/angelo/grant_operators.rst, "Audit") ----
# Judged by what each operator DOES (its execute, invoke and modal and the functions they call), never by its name.
# A grant widens a permission, trusts or approves anything, stores keys or sign-ins, spends credits, connects or
# installs code, sends the person's data out, or writes grant state; such an operator belongs in AUDIT.

_OPENS = ("opens a page, menu, card, dialog, browser tab or window, or switches what one shows; the person acts "
          "there, and a grant there runs only in its own press's C ticket")
_INPUT = ("routes the person's real pointer and key events for an Angelo surface: it acts only on events Blender "
          "delivers, and a grant it reaches runs in that press's C ticket (grant_guard)")
_NARROWS = "narrows: stops, cancels, declines, removes or forgets the person's work; never widens"
_ACCOUNT = ("narrows the person's accounts, sign-ins or consents (signs out, removes a connection, cancels a sign-in, "
            "disconnects an app, forgets its allowed scripts): never a grant, yet refused to agent code in C as grants "
            "are (grant_guard.ACCOUNT_OPERATORS, the G2 ruling)")
_INSPECTS = ("inspects or refreshes: reads and reports, or checks a connection the person already made, with what "
             "they already gave it")
_SCENE = ("an undoable edit of the open document the person sees (objects, nodes, materials, render settings, the "
          "view), or a local render of it")
_LAYOUT = "changes the interface's layout, mode or chat shown (editors, docks, windows, tabs); no data, no permission"
_LOCAL = ("edits the person's own local data (drafts, flows, library folders, snapshots, the brief) through its own "
          "dialog, and changes no permission")
_EXPORT = ("writes a file the person chose in a file browser, copies text for the person to use, or shows the scene "
           "in their browser over loopback with a token")
_IMPORT = ("brings a file the person chose, or an item already in their library, into the scene, chat or library; "
           "no provider is called")
NOT_A_GRANT = {
    **dict.fromkeys((
        "angelo.blockout_video_card", "angelo.mograph_fields_card", "angelo.openpbr_card", "angelo.pbr_paint_card",
        "angelo.pro_scene_card", "angelo.skin_voxel_card", "angelo.v27_char_card", "angelo.v27_physics_card",
        "angelo.v30_fluids_card", "angelo.v30_pipeline_card", "angelo.agent_macros_card", "angelo.studio_command_palette",
        "angelo.arch_cad_card", "angelo.foliage_studio", "angelo.game_dev_card", "angelo.jewelry_studio_card",
        "angelo.places_card", "angelo.vrm_panel", "angelo.fracture_damage_card",
        "angelo.hand_motion_card", "angelo.face_eye_card", "angelo.hair_card_studio_card", "angelo.ref_sandbox_card",
        "angelo.char_studio_card", "angelo.image_to_pbr_card",
    ), _OPENS),
    **dict.fromkeys((
        "angelo.fracture_edge_damage", "angelo.fracture_bake_shards", "angelo.fracture_damage_remove",
        "angelo.hand_motion_apply", "angelo.face_eye_motion", "angelo.char_pose_support",
        "angelo.hair_card_create", "angelo.hair_card_view_mode", "angelo.ref_sandbox_quick_mannequin", "angelo.ref_sandbox_import_garment",
        "angelo.char_extremity_detail", "angelo.char_foot_contact_setup", "angelo.char_foot_contact_bake",
        "angelo.hair_dynamics_setup", "angelo.hair_dynamics_add_collider",
        "angelo.hair_dynamics_hand_sweep_test", "angelo.hair_dynamics_remove",
        "angelo.hair_dynamics_cosserat_bake", "angelo.hair_dynamics_cosserat_reset",
        "angelo.char_frame_preset", "angelo.char_proportion_sculpt",
        "angelo.char_skin_reduce", "angelo.garment_fit_map", "angelo.garment_textile_bake",
        "angelo.hair_colorway_switch", "angelo.hair_custom_shapekeys", "angelo.hair_flow_checker",
        "angelo.hair_hm_fix_strands", "angelo.hair_hm_generate_all", "angelo.hair_hm_light_gizmo",
        "angelo.hair_hm_normals", "angelo.hair_hm_ring_layer", "angelo.hair_optimize_strands",
        "angelo.hair_physics_rig", "angelo.hair_refit_avatar", "angelo.hair_rhythm_vary",
        "angelo.hair_silhouette_split", "angelo.hair_strip_uv", "angelo.hair_sway_test",
        "angelo.hair_texture_studio_bake", "angelo.hair_tag_trace_view", "angelo.hair_trace_multiview_lock",
        "angelo.hair_turnaround_side_by_side", "angelo.image_to_pbr_generate", "angelo.image_to_pbr_preview",
        "angelo.scene_qa_select", "angelo.scene_qa_jump_frame",
        "angelo.anim_pivot_session_start", "angelo.anim_pivot_add", "angelo.anim_pivot_relocate",
        "angelo.anim_pivot_roll_key", "angelo.anim_pivot_session_bake", "angelo.anim_pivot_session_cancel",
        "angelo.cloth_to_bones", "angelo.full_to_phone_model",
        "angelo.garment_generate_undersleeve", "angelo.garment_bake_arm_correctives",
        "angelo.char_coupled_recipe", "angelo.anime_face_curves", "angelo.garment_multitier_skirt",
        "angelo.garment_costume_trim", "angelo.rig_secondary_chains", "angelo.weight_transfer",
        "angelo.jolt_bake_world", "angelo.jolt_restore_cache", "angelo.jolt_reset_rest",
        "angelo.hair_guide_cage_build", "angelo.hair_guide_cage_adjust", "angelo.hair_guide_cage_toggle_group",
    ), _SCENE),
    **dict.fromkeys((
        "angelo.export_groom_abc", "angelo.char_export_measure_csv", "angelo.char_foot_contact_export",
        "angelo.hair_colorway_batch_export", "angelo.hair_hm_export_maps", "angelo.hair_turnaround_compare",
        "angelo.hair_vrchat_export", "angelo.image_to_pbr_export", "angelo.hair_guide_cage_4view",
    ), _EXPORT),
    "angelo.image_to_pbr_pick": _IMPORT,
    "angelo.motion_ref_deck_add_file": _IMPORT,
    "angelo.motion_ref_deck_overlay": _INPUT,
    "angelo.scene_qa_baseline_accept": _LOCAL,
    "angelo.scene_qa_baseline_clear": _NARROWS,
    "angelo.jolt_free_cache": _NARROWS,
    **dict.fromkeys((
        "angelo.char_measure", "angelo.scene_qa_clearance", "angelo.scene_qa_run",
        "angelo.scene_qa_sweep", "angelo.server_offload_probe", "angelo.jolt_inspect_world",
        "angelo.clothing_rom_check", "angelo.reference_camera_check", "angelo.ipc_inspect_mesh",
    ), _INSPECTS),
    "angelo.macro_save_last": _LOCAL,
    "angelo.semantic_asset_reindex": _LOCAL,
    "angelo.macro_run": _EXPORT,
    "angelo.macro_batch_run": _EXPORT,
    "angelo.hair_texture_show": _OPENS,
    **dict.fromkeys(("angelo.hair_texture_draw", "angelo.hair_texture_layer", "angelo.hair_texture_select"), _SCENE),
    "angelo.pbr_brush_paint": _SCENE,
    "angelo.pbr_import_brushes": _IMPORT,
    "angelo.blockout_video_render": _EXPORT,   # Render passes under require_write_path, no provider call.
    "angelo.hair_dynamics_bake": ("bakes strand Hair Dynamics to disk inside Angelo Sim Cache "
                                  "(checked by require_write_path); no provider, account, consent or setting"),
    "angelo.ipc_bake_modifier": ("bakes Cloth/Soft Body modifier via Exact IPC to .bphys point cache on disk "
                                 "(checked by require_write_path) or shape keys; no provider, account, consent or setting"),
    # 2.1.0 attachment markup (v210-agent-ux).
    "angelo.markup_picture": ("opens the picture viewer on a picture of the chat (a chip's, the newest, or the 3D view "
                              "captured into the chat's own pictures): no file outside the chat, no consent, no spend"),
    "angelo.markup_viewer": ("the picture viewer's passive canvas: draws marks on a copy of the picture in memory; its "
                             "paid edits go through Media Studio's own guarded card, its Send is the composer's send"),
    "angelo.lasso_target_select": ("drags a lasso in the 3D view, captures that view into the chat's own pictures with "
                                   "read-only 3D spatial context, and opens the picture viewer: no file outside the "
                                   "chat, no scene edit, no consent, no spend"),
    **dict.fromkeys((
        "angelo.show_about", "angelo.about", "angelo.welcome", "angelo.whats_new", "angelo.bake_maps", "angelo.learn",
        "angelo.conversations", "angelo.connection_menu", "angelo.game_physics", "angelo.changes", "angelo.flow_connect", "angelo.render_engines", "angelo.library_open", "angelo.open_media_studio",
        "angelo.toggle_studio", "angelo.show_flows", "angelo.toggle_chat", "angelo.open_chat", "angelo.flow_open",
        "angelo.flow_open_recipe", "angelo.external_app_open", "angelo.waiting_chat_open", "angelo.skeleton_check",
        "angelo.photo_drop", "angelo.media_open_image", "angelo.crash_report_last", "angelo.approval_policy",
        "angelo.retopology", "angelo.face_card", "angelo.anim_layers_show",
        "angelo.bevel_edit_tool",   # Edit Bevels (doc/angelo/bevel_edit.rst): opens its card on the active mesh.
    ), _OPENS),
    **dict.fromkeys((
        "angelo.asset_browser_input", "angelo.asset_shelf_add_input", "angelo.card_host",
        "angelo.chat_launcher_input", "angelo.chat_input", "angelo.connect_hero", "angelo.flow_menu",
        "angelo.flow_window_input", "angelo.intro", "angelo.library_input", "angelo.providers_page_input",
        "angelo.render_region_input", "angelo.session_rail_input", "angelo.studio_input", "angelo.owned_area_key",
        "angelo.helper_wheel",   # Quick Helpers' wheel: the person's pointer and keys choose; a choice runs as a click.
    ), _INPUT),
    **dict.fromkeys((
        "angelo.flow_stop", "angelo.job_cancel", "angelo.server_offload_cancel",
        "angelo.dismiss_native_suggestion", "angelo.decline", "angelo.stop", "angelo.remove_reference",
        "angelo.studio_library_off", "angelo.studio_library_free", "angelo.narrow",
        "angelo.clear_default_project_folder", "angelo.clear_project_folder",
        "angelo.foliage_cancel_generate",
        "angelo.cancel_component_pack",
    ), _NARROWS),
    **dict.fromkeys((
        "angelo.team_sign_out", "angelo.team_cancel_sign_in", "angelo.cancel_signin", "angelo.quick_connect_cancel",
        "angelo.connection_remove", "angelo.external_app_disconnect",
    ), _ACCOUNT),
    **dict.fromkeys((
        "angelo.performance_summary", "angelo.studio_library_report", "angelo.bake_maps_note",
        "angelo.diag_bind_compare", "angelo.diag_bind_snap", "angelo.diag_cloth_check",
        "angelo.diag_cloth_playback_scan", "angelo.diag_face_sweep", "angelo.diag_hair_audit",
        "angelo.diag_prov_check", "angelo.diag_prov_pin", "angelo.diag_sk_compare", "angelo.diag_sk_snap",
        "angelo.jewelry_preflight", "angelo.vrm_validate",
        "angelo.scene_qa_run", "angelo.scene_qa_sweep", "angelo.scene_qa_clearance",
        "angelo.server_offload_probe",
    ), _INSPECTS),
    **dict.fromkeys((
        "angelo.flow_place_character", "angelo.flow_place", "angelo.flow_drop_items", "angelo.flow_add_recipe",
        "angelo.flow_pick_image",
        "angelo.flow_edit_text", "angelo.game_physics_edit_fit", "angelo.library_recover",
        "angelo.media_add_to_scene", "angelo.media_apply_to_selected", "angelo.media_drop",
        "angelo.render_engine_set", "angelo.render_region", "angelo.render_region_again",
        "angelo.render_region_revert", "angelo.render_region_draw", "angelo.select_through", "angelo.tension_map",
        "angelo.uv_checker", "angelo.uv_checker_toggle", "angelo.studio_turn_into_flow", "angelo.scatter",
        # Scatter's wind, paint brush and Make Editable (doc/angelo/scatter.rst): undoable edits of a scatter system
        # in the file (a wind object reading it; painted points on its own mesh; linked duplicates in new collections).
        "angelo.scatter_wind", "angelo.scatter_paint", "angelo.scatter_realize",
        # Rebuild Scatter (doc/angelo/scatter.rst): an undoable rebuild of a scatter system's own node group.
        "angelo.scatter_rebuild",
        "angelo.camera_look", "angelo.shape_cut",
        # Camera autofocus (doc/angelo/camera_look.rst, Autofocus): the camera's depth-of-field settings, and Bake's
        # focus distance keys (Key Focus Distance and Bake: the first key and the bake as one Undo step); each one
        # undoable, no file, account or setting.
        "angelo.camera_autofocus", "angelo.camera_autofocus_bake", "angelo.camera_autofocus_key_and_bake",
        "angelo.uv_layout", "angelo.uv_layout_run",
        "angelo.restore_checkpoint", "angelo.web_shader_uniforms", "angelo.splat_to_mesh", "angelo.fit_collision",
        # Rigging (v210-rigging, 2026-11-18; doc/angelo/rigging.rst): each an undoable edit of the armature in hand or a
        # new game rig beside it; none reads or writes a file, an account or a setting.
        "angelo.retarget_animation", "angelo.make_game_rig", "angelo.extract_root_motion", "angelo.pose_body",
        "angelo.add_ik_controls", "angelo.set_ik_fk",
        # Detail Kit (native-detail-kit, 2026-11-26; doc/angelo/detail_kit.rst): one undoable modifier, a new cables
        # object or the kit's node groups added to the open file; none reads or writes a file, account or setting.
        "angelo.detail_panels", "angelo.detail_cables", "angelo.detail_kit",
        # Its fasteners, grilles and cloth (gap-detailpieces, 2026-12-01): one undoable modifier on the active mesh.
        "angelo.detail_pieces",
        # Twist limits (gap-twist-220; doc/angelo/rigging.rst "Twist limits"): a range and a role mark as each role pose
        # bone's own properties on the armature in hand, one undoable edit; no file, account or setting.
        "angelo.set_twist_limits",
        # Its posing limit: Limit Rotation constraints and drivers on the armature in hand, one undoable edit, put on or
        # taken off; no file, account or setting.
        "angelo.twist_limits_posing",
        # Insert Detail (doc/angelo/bevel_edit.rst): one undoable boolean union of the detail into the surface.
        "angelo.insert_detail",
        # Edit Bevels' card Apply / Remove (doc/angelo/bevel_edit.rst): internal; runs the bevel edit the person
        # previewed on the open card's mesh as one undoable step; nothing else.
        "angelo.bevel_edit_commit",
        # Rig from Markers' proposal (2.1.0 review scope): stores the markers found as two custom properties on the mesh for
        # the person to check; rigs nothing.
        "angelo.auto_rig_propose",
        # Face Expressions (native-face-rig; doc/angelo/face_expressions.rst): markers parented to the face mesh, shape
        # keys on the chosen meshes, a control armature with drivers; each one undoable, no file, account or setting.
        "angelo.face_markers", "angelo.face_expressions", "angelo.face_controls",
        # Live face capture's recording: the frames already arriving, keyed onto the chosen faces (undoable). Opening
        # the port (angelo.face_live) is a grant: AUDIT.
        "angelo.face_live_record",
        # Sky and Sun and the light tools (light-sky, 2026-11-26; doc/angelo/sky_atmosphere.rst, light_tools.rst): each
        # an undoable edit of the scene's World, lights and their pattern cards, or a card that changes nothing until
        # one of those runs; none reads or writes a file, an account or a setting.
        "angelo.sky", "angelo.light_place", "angelo.light_rig", "angelo.light_adjust", "angelo.light_shape",
        "angelo.light_list",
        # Decals (doc/angelo/decals.rst): the hand tool's placements, a decal's library item, a re-projection, the
        # bake into the host's own packed images and its undo; none reads or writes a file, an account or a setting.
        "angelo.decal_place", "angelo.decal_set_item", "angelo.decal_project_again", "angelo.decal_bake",
        "angelo.decal_unbake",
        # Quick Helpers (native-helpers, 2.2.0; doc/angelo/helpers.rst): each one undoable edit of the chosen objects
        # (placement, origin, a modifier, a mirrored copy, a tidied mesh, collections or what a view layer shows).
        "angelo.set_down", "angelo.place_origin", "angelo.line_up", "angelo.distribute", "angelo.mirror_across",
        "angelo.tidy_mesh", "angelo.add_modifier", "angelo.collect", "angelo.solo_collection",
        # v2.3.0 Anime & Stylized Toolkit, Hand Grab and Shape Key Toolkit: undoable scene/mesh/pose edits only.
        "angelo.anime_cel_shader", "angelo.anime_outline", "angelo.anime_face_normals", "angelo.anime_lineart",
        "angelo.anime_hair_strand", "angelo.anime_lighting", "angelo.hand_grab_prop",
        # v2.4.0 Stylized Hair Toolkit: undoable scene/curve/mesh/material/pose-lock edits only.
        "angelo.stylized_hair_draw", "angelo.stylized_hair_panel", "angelo.stylized_hair_bridge",
        "angelo.stylized_hair_thicken", "angelo.stylized_hair_braid", "angelo.stylized_hair_pose_lock",
        "angelo.stylized_hair_highlight", "angelo.stylized_hair_branch", "angelo.stylized_hair_brush",
        "angelo.stylized_hair_crown", "angelo.stylized_hair_crown_normals", "angelo.stylized_hair_edges_to_curves",
        "angelo.stylized_hair_extras", "angelo.stylized_hair_fill_gap", "angelo.stylized_hair_fit_depth",
        "angelo.stylized_hair_inspect", "angelo.stylized_hair_live_toggle", "angelo.stylized_hair_mesh_brush",
        "angelo.stylized_hair_mirror", "angelo.stylized_hair_outline", "angelo.stylized_hair_profile_editor",
        "angelo.stylized_hair_scissors", "angelo.stylized_hair_trace_view",
        "angelo.shape_key_batch", "angelo.shape_key_cleanup", "angelo.shape_key_sort", "angelo.shape_key_sync",
        # v2.4.0 / v2.5.0 Profile-Free Avatar Clothing Refit & Multi-Layer Fit (doc/angelo/clothing_refit.rst): undoable scene/mesh/pose/driver edits only.
        "angelo.cloth_refit", "angelo.cloth_refit_multilayer", "angelo.cloth_refit_clipping",
        "angelo.cloth_refit_export", "angelo.cloth_refit_restore", "angelo.fabric_physics",
        # v2.5.0 Garment Studio (doc/angelo/garment_studio.rst): undoable scene/mesh/material/modifier edits only.
        "angelo.garment_draw_panel", "angelo.garment_sketch_folds", "angelo.garment_pattern_create",
        "angelo.garment_sew_drape", "angelo.garment_quad_finalize", "angelo.garment_trim_shade",
        "angelo.garment_stylized_folds", "angelo.garment_extract_patterns", "angelo.garment_pattern_edit",
        "angelo.garment_auto_arrange", "angelo.garment_measure_ease", "angelo.garment_diagnose",
        "angelo.garment_live_drape", "angelo.garment_flat_retopo", "angelo.garment_procedural_shell",
        "angelo.garment_tailor_seam_modal",
        "angelo.deformable_simulate", "angelo.deformable_reset",
        "angelo.ipc_free_cache", "angelo.ipc_restore_cache", "angelo.wrinkle_tension_maps",
        # v2.5.0 Character Modeling Precision Pack (doc/angelo/char_precision.rst): undoable mesh/shape-key edits & read-only audit.
        "angelo.retopo_surface_draw", "angelo.retopo_insert_loop", "angelo.retopo_extend_strip",
        "angelo.mesh_set_flow", "angelo.mesh_flow_connect", "angelo.mesh_smart_extrude",
        "angelo.pose_rbf_capture", "angelo.ref_board_audit", "angelo.ref_board_load_images",
        "angelo.hair_sculpt_polish",
        # v2.5.0 Character Conform (3D Head+Body Conform & 2D Turnaround Silhouette Fit): undoable mesh/rig/shape-key edits & read-only detection.
        "angelo.char_conform_run", "angelo.char_conform_detect_landmarks",
        "angelo.char_conform_restore", "angelo.char_conform_pin_modal",
        # v2.5.0 Rig & Skinning Transfer (target-preserving donor rig, COR helpers, correctives & joint-nudge refit): undoable mesh/rig edits only.
        "angelo.rig_transfer_run", "angelo.rig_transfer_refit", "angelo.rig_transfer_restore",
        "angelo.rig_transfer_joints_modal", "angelo.rig_transfer_build_studio_donor",
        # v2.5.0 Takes & Render Overrides (doc/angelo/takes.rst): undoable scene take switches & batch render.
        "angelo.take_manage", "angelo.take_batch_render",
        # v2.5.0 Light Mixer & Gobos/IES (doc/angelo/light_mixer.rst): undoable light-group mixing & procedural gobo nodes.
        "angelo.light_mixer_setup", "angelo.light_mixer_push", "angelo.light_gobo_apply",
        # v2.5.0 Animator Tactile Pack (doc/angelo/animator_pack.rst): undoable space switch, bone masks, ghost overlay,
        # interactive 3D motion trail knot editor, live tactile hand feel, full-body puppet posing, foot planting, mirror paste & tweening.
        "angelo.anim_space_switch", "angelo.anim_leg_antipop", "angelo.anim_bone_mask", "angelo.anim_ghost_overlay",
        "angelo.anim_motion_trail_edit",
        "angelo.anim_sliders_toggle", "angelo.anim_slider_apply", "angelo.anim_slider_scrub",
        "angelo.anim_temp_pivot_create", "angelo.anim_temp_pivot_bake", "angelo.anim_xform",
        "angelo.anim_global_offset", "angelo.anim_repath_extract", "angelo.anim_repath_apply",
        "angelo.anim_apply_ease_preset", "angelo.anim_even_speed", "angelo.anim_face_travel",
        "angelo.anim_mirror_animation", "angelo.anim_selection_set",
        "angelo.tactile_hand_feel", "angelo.tactile_hand_feel_apply",
        "angelo.puppet_pose_modal", "angelo.pose_tween_slider",
        "angelo.puppet_pose_plant_feet", "angelo.puppet_pose_fit_ground",
        "angelo.puppet_pose_mirror", "angelo.puppet_pose_tween",
        # v2.5.0 Volume SDF, Parametric Array, Metric UV & 2.5D Snap (doc/angelo/volume_array.rst): undoable mesh/UV/snap edits.
        "angelo.volume_sdf_build", "angelo.parametric_array_build", "angelo.uv_real_world_scale", "angelo.snap_25d",
        # v2.5.0 Custom Shelves & Workflow Migrator Coach (doc/angelo/shelves_migrator.rst): allowlisted non-grant shelf & pie UI.
        "angelo.shelf_run_item", "angelo.custom_pie_open", "angelo.toggle_proportional_edit",
        # Pixel Art (2.2.0, doc/angelo/pixel_art.rst): the set-up is one Undo step on the active mesh (a UV map, a
        # texture, one material, a palette); each Pixel Pencil stroke is one native Undo step on that texture.
        "angelo.pixel_art", "angelo.pixel_paint",
        # Flesh (flesh-220, 2026-11-26; doc/angelo/flesh.rst): a Flesh modifier, its measured thickness attribute and its
        # collider collection on the posed meshes in hand, each one Undo step; no file, account or setting.
        "angelo.flesh", "angelo.flesh_measure", "angelo.flesh_colliders",
        # Animation layers (native-anim-layers, 2.2.0; doc/angelo/animation_layers.rst): each an undoable edit of the
        # layers of the active object's own Action; none reads or writes a file, an account or a setting.
        "angelo.anim_layer", "angelo.anim_layer_add", "angelo.anim_layer_remove", "angelo.anim_layer_move",
        "angelo.anim_layer_merge", "angelo.anim_layer_flatten",
        # v3.0.0 Foliage Studio, Pattern CAD, Jewelry Studio, Pose Connector, Realtime Fur, Surface Effects & VRM scene ops.
        "angelo.foliage_brush", "angelo.foliage_edit_op", "angelo.foliage_object_mode",
        "angelo.foliage_paint_generated", "angelo.foliage_species_op", "angelo.foliage_stroke",
        "angelo.foliage_toggle_paint",
        "angelo.garment_pattern_editor", "angelo.garment_pattern_snapshot", "angelo.garment_pattern_template",
        "angelo.jewelry_gem_build", "angelo.jewelry_mm_scene", "angelo.jewelry_ring_build",
        "angelo.motion_combo_drag_strip", "angelo.motion_combo_drop_clip", "angelo.motion_combo_generate_all_gaps",
        "angelo.motion_combo_reorder_clip", "angelo.motion_combo_revise_gap",
        "angelo.motion_combo_toggle_ghost_overlay",
        "angelo.motion_prompt_strip_add", "angelo.motion_prompt_strip_edit", "angelo.motion_prompt_strip_resize",
        "angelo.motion_prompt_strip_remove", "angelo.motion_prompt_sequence_generate",
        "angelo.motion_preview_mannequin", "angelo.motion_apply_preview_to_rig",
        "angelo.realtime_fur", "angelo.remove_realtime_fur", "angelo.restyle_realtime_fur",
        "angelo.surface_effect", "angelo.vrm_auto_setup", "angelo.vrm_bake_springs", "angelo.vrm_create_humanoid", "angelo.vrm_list_op", "angelo.vrm_make_mtoon",
        # v3.2.0 3DGS editing/relighting, node-graph co-authoring, visual 3D diff & Scene QA navigation: undoable scene ops.
        "angelo.gsplat_crop", "angelo.gsplat_relight", "angelo.gsplat_composite",
        "angelo.mesh_to_gsplat", "angelo.node_graph_arrange", "angelo.node_graph_coauthor_tidy", "angelo.visual_3d_diff",
        "angelo.scene_qa_select", "angelo.scene_qa_jump_frame",
        # v4.0.0 Animated Mesh-to-3DGS & Triangle-Bound Splat Studio: undoable scene ops.
        "angelo.gsplat_mesh_to_animated", "angelo.gsplat_bind_to_mesh",
        "angelo.gsplat_optimize", "angelo.gsplat_density_heatmap", "angelo.gsplat_unbind_rig",
        # v4.0.0 Painterly Foliage & Stylized Canopy Studio: undoable scene ops.
        "angelo.painterly_foliage_quick", "angelo.painterly_foliage_create_tree",
        "angelo.painterly_foliage_dress_proxy", "angelo.painterly_foliage_restyle_mesh",
        "angelo.painterly_foliage_bake_game_ready",
        # v4.0.0 Body Jiggle Studio: undoable scene ops & interactive 3D ellipsoid modal.
        "angelo.body_jiggle_setup", "angelo.body_jiggle_regions_modal",
        "angelo.body_jiggle_test_bounce", "angelo.body_jiggle_remove",
        # v4.0.0 TreeGen Native Botany (ProcThreeTree v2.25.0): local C++ procedural geometry & PBR scene ops.
        "angelo.treegen_grow", "angelo.treegen_pick_species", "angelo.treegen_sync_active",
        "angelo.treegen_ground", "angelo.treegen_water", "angelo.treegen_bake_lods",
        # v4.0.0 Procedural Crowd Studio: undoable scene ops.
        "angelo.crowd_create", "angelo.crowd_from_roads",
        "angelo.crowd_sim_rvo", "angelo.crowd_realize",
    ), _SCENE),
    "angelo.scene_qa_baseline_accept": _LOCAL,
    "angelo.gsplat_to_quad_pbr": _EXPORT,   # Writes optional baked PBR PNG maps under require_write_path; no provider call.
    "angelo.gsplat_export_4dgs": _EXPORT,   # Writes 4DGS SPZ v2 / PLY sequence & manifest under require_write_path; no provider call.
    "angelo.crowd_export": _EXPORT,         # Writes crowd glTF + VAT + CSV + tracks.bin + shaders under require_write_path; no provider call.
    "angelo.foliage_generate": ("local procedural photo-to-foliage extraction when use_ai=False (no provider call); "
                                "when use_ai=True, refuses grant_guard.script_running() and requires a single-use "
                                "foliage_approval token bound to the approved photo SHA-256, cost and frozen providers "
                                "minted only by its own invoke_props_dialog confirmation"),
    "angelo.pixel_hover": ("the Pixel Pencil's hover outline: follows the person's real pointer over the 3D view or "
                           "Image Editor and draws the texels a click would paint; it writes nothing"),
    "angelo.pixel_art_check": ("measures the active mesh's pixel art (texel density, colors used, sampling) and "
                               "reports it"),
    "angelo.pixel_art_export": ("writes the PNG the person confirmed in its save browser and, when asked, the palette "
                                "(.gpl) beside it, vouched for that call only; a path a script names is refused "
                                "(owned_paths.require_writable), and nothing is written unless both may be"),
    **dict.fromkeys(("angelo.detail_card", "angelo.anime_card", "angelo.hand_grab_card", "angelo.shape_key_card",
                     "angelo.stylized_hair_card", "angelo.cloth_refit_card", "angelo.garment_studio_card",
                     "angelo.char_precision_card", "angelo.char_conform_card", "angelo.rig_transfer_card", "angelo.takes_card", "angelo.light_mixer_card",
                     "angelo.animator_pack_card", "angelo.volume_array_card", "angelo.shelves_migrator_card"),
                    _OPENS),   # Opens a native corner card; its controls run only undoable scene edits.
    **dict.fromkeys(("angelo.shape_key_preset_save", "angelo.shape_key_preset_load"),
                    "reads or writes a shape-key JSON preset file at the path the person chose (or a script's "
                    "confined path checked by owned_paths.require_writable); no account, consent, spend or setting"),
    "angelo.garment_import_pattern": ("reads a DXF-AAMA or SVG 2D sewing pattern file chosen by the person in its "
                                      "file browser and creates flat pattern meshes in the scene; no account, consent, spend or setting"),
    "angelo.garment_export_pattern": ("writes a DXF-AAMA 2D sewing pattern file at the path the person confirmed in "
                                      "its save browser (checked by owned_paths.require_writable); no account, consent, spend or setting"),
    "angelo.wrinkle_export_pack": ("writes baked dynamic wrinkle PNG maps and wrinkle_pack.json into the export folder "
                                   "the person confirmed in its file browser (checked by owned_paths.require_writable); "
                                   "no account, consent, spend or setting"),
    "angelo.ref_board_audit_sheet": ("writes a 5-view character pre-review audit JSON sheet to the user-chosen path "
                                     "(checked by owned_paths.require_writable) or returns it in memory; no account, "
                                     "consent, spend or setting"),
    "angelo.visual_diagnostic_sheet": ("captures a read-only turnaround or B&W silhouette PNG contact sheet to the "
                                       "user-chosen or project path (checked by owned_paths.require_writable) and "
                                       "optionally shows it in the Image Editor; no account, consent, spend or setting"),
    "angelo.uv_inspect": ("turns on the UV editor's inspection overlay (doc/angelo/uv_inspect.rst), switching to the "
                          "UV Editing workspace when none is open (leaving Director without saving the startup "
                          "preference); reads UVs, writes no data, file, account or setting"),
    "angelo.decal_add_images": ("adds picture files the person chose in Blender's file browser (or a script named, "
                                "its paths checked by the confinement as every operator's are) to the file as decal "
                                "pictures: an undoable edit; no provider, account, consent or setting"),
    "angelo.decals": ("opens the Decals card: the person picks a library decal there and starts the hand tool or a "
                      "bake with its own buttons (undoable scene edits); no file, consent or spend"),
    **dict.fromkeys((
        # Rig from Markers (v210-rigging, 2026-11-18; doc/angelo/rigging.rst, "Rig from Markers"): the marker modal only draws until
        # Enter; both then build a Rigify rig beside the mesh and skin it, one Undo step, no file read or written.
        "angelo.auto_rig", "angelo.auto_rig_markers",
    ), _SCENE + "; only the person builds (agent code's angelo.auto_rig, run or invoked, and its markers are refused: "
                "review_first; rig_auto.build is a grant entry); the person's "
                "run also turns on Blender's bundled Rigify add-on in Preferences when it is off, as "
                "they would there, and says so (Rigify registers its rig types only with its preferences entry). That "
                "grants nothing to the agent, an account or a path"),
    **dict.fromkeys((
        "angelo.editor_type", "angelo.dock_side", "angelo.pop_out", "angelo.return_dock", "angelo.switch_session", "angelo.new_chat",
        "angelo.workspace_tab_add",
    ), _LAYOUT),
    **dict.fromkeys((
        "angelo.checkpoint_retention", "angelo.checkpoint_settings",
        "angelo.learn_teach", "angelo.learn_coach", "angelo.learn_guide_clear", "angelo.learn_hair_guide",
        "angelo.flow_save_recipe", "angelo.studio_prompt", "angelo.chat_example", "angelo.multiline",
        # Save Version: saves the open file where the person saved it, and a numbered copy beside it; an unsaved file
        # opens Blender's Save As browser.
        "angelo.save_version",
        "angelo.analyze_blend_size",
    ), _LOCAL),
    "angelo.save_version_publish": ("internal one-tick modal that pops an already-published Save Version outcome from "
                                    "helpers_save_continue and reports it to the status bar (refused under script "
                                    "confinement); writes no files, changes no scene data, and grants, spends or "
                                    "widens nothing"),
    **dict.fromkeys((
        "angelo.export_action_clips",   # Rigging: the file the person picks in its save browser, and clips beside it.
        "angelo.export_vmd",            # MikuMikuDance motion bake to the .vmd file the person picks in its save browser.
        "angelo.export_3mf", "angelo.export_casting_stl", "angelo.export_dae", "angelo.export_dxf",
        "angelo.export_pmx", "angelo.export_vrm", "angelo.export_vrma", "angelo.export_x3d",
        "angelo.save_compact_blend",    # Writes a compact stock .blend or reversible .angelo file/bundle chosen by the person.
        "angelo.save_back_to_angelo",   # Re-encodes an opened .angelo working copy bit-exact back to its source .angelo with backup.
        ), _EXPORT),
    **dict.fromkeys((
        "angelo.attach_reference", "angelo.studio_workflow_image",
        "angelo.flow_pick_image_file", "angelo.media_add_to_chat", "angelo.media_drop_ui",
        "angelo.face_capture",          # A face-tracking take the person picks, keyed onto their faces (undoable).
        "angelo.import_pmx",            # Imports a local .pmx model file chosen by the person (undoable).
        "angelo.import_vmd",            # Imports a local .vmd/.vpd motion or pose file chosen by the person (undoable).
        "angelo.arch_cad_pick_file",    # Picks a local STEP/IGES/DXF/DWG/3DM/IFC file for the CAD & Architecture card.
        "angelo.import_cad",            # Imports a local STEP/IGES/DXF/DWG/3DM file chosen by the person (undoable).
        "angelo.import_vrm",            # Imports a local VRM 1.0/0.x avatar file chosen by the person (undoable).
        "angelo.import_vrma",           # Imports a local VRM 1.0 Animation (.vrma) file chosen by the person (undoable).
        "angelo.face_audio_lipsync",    # Reads a local WAV/VSE audio track to key ARKit-52 lip-sync curves (undoable).
        "angelo.semantic_asset_search", # Searches local/studio asset index and pulls matched file into scene (undoable).
        "angelo.open_angelo_scene",     # Opens or unpacks a local SHA-256 verified .angelo file or multi-scene bundle chosen by the person.
        ), _IMPORT),
    # One at a time, where a group's sentence would not say why.
    'angelo.discard_native_preview': "throws away a retained preview the agent built: narrows; the agent's own discard only says on its card what is lost",
    'angelo.flow_create': "makes a new Generation Flow, from a template or empty, in the open document: an undoable edit; the agent's angelo_flow_build asks on its card",
    'angelo.flow_new': "makes an empty Generation Flow in the node editor: an undoable edit; the agent's angelo_flow_build asks on its card",
    'angelo.flow_choose': "picks which result of a flow step goes on: the person's own choice; the agent's angelo_flow_choose asks on its card",
    'angelo.studio_folder': "makes a new Media Studio folder from its own dialog; the agent's angelo_studio_create_folder asks on its card",
    'angelo.studio_import_3d': "imports a generated model into the scene after its own confirmation: an undoable edit; the agent's angelo_studio_import_3d asks on its card",
    'angelo.studio_files': "adds images the person chose in a file browser to Media Studio's library or form; no provider is called; the agent's angelo_studio_import_image asks on its card",
    'angelo.studio_asset': "moves a Media Studio item to another folder from its own dialog; the agent's angelo_studio_move_asset asks on its card",
    'angelo.studio_asset_action': "stops a running Media Studio job (narrows) or attaches a finished item to the form; the agent's angelo_studio_stop asks on its card",
    'angelo.director_toggle': "switches Director and Manual; the agent's angelo_set_workspace_mode asks on its card; no data, no permission",
    'angelo.director_toggle_viewport': "Director's Ctrl+Option+D over the 3D view, as director_toggle; no data, no permission",
    'angelo.check_signin': "runs the native CLI's own status check for a sign-in the person made (login stays off); sends nothing of theirs",
    'angelo.connection_check': "checks a connection the person made: the CLI's status command, or one request on its saved key to see that it still works",
    'angelo.endpoint_test': "sends a few short requests on a custom endpoint's saved key to check it answers: a small spend the person asked for on a connection they made",
    'angelo.personal_endpoint_test': "sends a few requests to a model server the person added on their own network, with its saved key, to check it answers; nothing is billed",
    'angelo.refresh_models': "asks the person's connected providers for their model lists; prepares the chat with the connection already chosen (prepare_controller, an entry that refuses inside agent code)",
    'angelo.model_picker': 'opens the model picker and asks connected providers for their model lists; prepares the chat with the connection already chosen (prepare_controller, as refresh_models)',
    'angelo.enhancer_refresh': "asks the person's connected providers for their model lists, for AI Enhance's picker",
    'angelo.team_refresh': 'asks the team console which providers the signed-in team offers, on the sign-in the person made',
    'angelo.check_for_updates': "asks Angelo's update feed whether there is a newer release; downloading and installing are the update card's ticketed buttons",
    'angelo.update_show': "shows the update card, or asks the update feed first; installing is the card's ticketed button",
    'angelo.restart_save_as': ("Save and Restart's Save As of an untitled file: saves the open document to the file the "
                               "person chose in its own File Browser (Blender's Save As, judged by the native write "
                               "guard). The restart it lets continue was decided by the person's Restart to Update and "
                               "Save and Restart presses, and without that restart's random token it only saves: it "
                               "commits nothing on the agent's behalf, installs, spends or widens nothing"),
    'angelo.send_feedback': "opens the feedback form in the browser; the URL carries the app version and system, as stock Blender's does, and the person sends the form",
    'angelo.team_open_console': "opens a page of the team console in the browser; nothing is sent beyond the page's address",
    'angelo.copy_login': "copies a native CLI's sign-in command (and its CODEX_HOME path) for the person to run themselves; it signs nothing in",
    'angelo.team_copy_sign_in_link': 'copies the link of a team sign-in the person started; it carries the OAuth state and PKCE challenge but never the verifier, which stays in Angelo, so the link alone completes no sign-in',
    'angelo.library_credits': 'copies the attribution text of the Library items this file uses',
    'angelo.settings': 'opens Preferences at AI Providers; every change there is its own guarded control',
    'angelo.crash_save_report': 'writes a crash report to a file the person chose in a file browser; nothing is sent',
    'angelo.studio_export': 'copies a Media Studio file to a new path the person chose in a file browser, never over an existing file',
    'angelo.job_open': "shows a finished job's output file in the system's file browser or viewer",
    'angelo.studio_video': "adds Media Studio videos to the Sequencer (an undoable edit), or opens one in the system's player or file browser; the confinement refuses the last two to scripts",
    'angelo.export_splat_ply': "writes the selected splats to a PLY file the person confirmed in its save browser (which starts in the document's folder with one clean name); a path a script names is refused anywhere outside Angelo's own folders and files",
    'angelo.engine_export': ("writes one local game-engine file through the checked file browser destination "
                             "for this invocation. The agent's export asks on its own approval card"),
    'angelo.web_export': "writes a web export to a file the person chose; the agent's own export asks on its approval card, and the confinement refuses a script's write outside the project",
    'angelo.web_preview': "serves the scene to the person's browser on 127.0.0.1 with a token and a Host check, or stops it; the agent's own preview asks on its approval card",
    'angelo.workspace_mode': "switches Director and Manual; the agent's own switch asks on its approval card; no data, no permission",
    'angelo.top_bar_scene': "the top bar's scene menu (SCENE_MENU): shows a scene in the window, as Blender's scene selector does; no data, no permission",
    'angelo.delete_conversation': 'moves a chat to Recently Deleted; its saved options go with it and grant nothing while it is there',
    'angelo.rename_conversation': "changes a chat's title only; its options are untouched",
    'angelo.restore_conversation': 'brings a deleted chat back with the options the person had given it (approval level, Fast, model): their own earlier grant restored as it was, never a wider one',
    'angelo.inherit_chat': 'starts a fresh chat on the open document carrying only bounded, redacted historical context from the current chat; carries no approvals, script consent, folder grants, or native session and arms RecoveryBarrier before any scene edit',
    'angelo.project_brief': "saves the person's edits of a chat's Project Brief from its own dialog; the brief is context, not a permission",
    'asset.angelo_drag': 'starts the drag of Media Studio items the person pressed on, as the Asset Browser drags assets',
    'asset.angelo_media_drop': ("hands a drop of Media Studio items to angelo.media_drop or media_drop_ui, which put "
                                "items already in the person's library into the scene, chat or Media Studio; no "
                                "provider is called"),
    'asset.angelo_media_cannot_drop': "refuses: its poll is always false (its reason is the drop's tooltip), its exec cancels",
    'node.angelo_drop_assets': 'adds the dragged images as nodes where the person dropped them: an undoable edit',
    'sculpt.angelo_sculpt_pass': "a bounded sculpt pass with Blender's own brushes on the active object: one undoable step",
    'sculpt.angelo_sculpt_program': "up to eight bounded sculpt passes with Blender's own brushes: one undoable step",
    "angelo.commit_native_job": ("continues an approval already given: _commit_native_job refuses unless the call is "
                                 "authorized (approve, in AUDIT, authorizes it)"),
    "angelo.library_add": ("adds a free item from Angelo's public library catalog (no account, no credits); library "
                           "items added to the scene are not grants"),
    "angelo.studio_url": ("adds a public image URL to Media Studio's form; nothing is fetched until the person's "
                          "Generate (studio_generate, in AUDIT)"),
    "angelo.studio_library_on": ("puts Media Studio's own folder back in Preferences' Asset Libraries, as adding it "
                                 "there by hand does; no permission, no code"),
    "angelo.use_project_brief": ("confirms that a chat's public notes belong to this project, after its exact review; "
                                 "its dialog and code grant no edits, files, paid use or approvals"),
    "angelo.chat_rules": _OPENS,   # The chat's Rules page; its saves are the page's own ticketed controls.
    # Motion from Words and In-between (doc/angelo/ai_motion.rst): each opens its card on the selected rig. Accepting
    # a licence and Download (which installs the private runtime) are the card's own buttons, run in their press's C
    # ticket; Make the Motion / Fill submits a MOTION job through the job manager's admission (the person's), as the
    # agent's angelo_job_start does. An action and any requested combo effects share the job's Undo step.
    **dict.fromkeys(("angelo.ai_motion", "angelo.ai_inbetween", "angelo.motion_combo"), _OPENS),
    # Unreal 5.9 render engine (doc/angelo/unreal_render.rst): only stops the user's local AgentEditor worker
    # subprocess and removes its temporary scratch folder (restart lets the next render start fresh).
    "angelo.unreal_render_stop": ("stops the local Unreal Engine 5.9 AgentEditor render worker subprocess and "
                                  "removes its temporary scratch workspace; narrows only, no grant or permission change"),
    "angelo.unreal_render_restart": ("stops the local Unreal Engine 5.9 AgentEditor render worker subprocess and "
                                     "clears its scratch workspace so the next render starts fresh; narrows only, "
                                     "no grant or permission change"),
}


# State files. Keys: "module.NAME" for a module-level constant; "path:<literal>" for a string literal used as a path part
# (x / "name", os.path.join(.., "name"), Path(.., "name"), .joinpath, .with_name), files and folders alike: a state
# file whose name is built in place, or held in a folder named in place, is never missed for having no constant.
_G_WHO = ("who may act on Angelo or connect to it: outside apps' registry, access levels, keys, organization record "
          "and allowed script files, the local endpoint and socket, the engine link's token record (Angelo's and the "
          "Unreal plugin's copy) and the access records a takeover owes; written only on the person's click "
          "(external_app_connect, external_app_copy_setup, godot_link: AUDIT)")
_G_APPROVAL = ("standing approval and each chat's approval policy: the always-allow list and its revocation marker, "
               "a chat's saved options (approval level, Fast, model, effort: set_options, an AUDIT entry), deleted "
               "chats' included, and a chat's lease (session_lease: which Angelo process may save the chat; a "
               "stolen or forged one stops the open chat's saves, and so its work, or lets another process write "
               "that chat's file)")
_G_SIGNIN = ("sign-ins and keys: connection records, native CLI homes and their auth files, the Fab browser profile's "
             "binding, the cache-affinity secret and the snapshot seal's key")
_G_TRUST = "which TLS keys Angelo refuses: removing one widens trust"
_G_PRIVATE = ("what is private: the registry of private stores and retained native profiles, and the bases of "
              "Angelo's state folders (private_roots); whatever lies under them is refused to the file tools")
_G_POLICY = "policy that limits Angelo: the team's and the computer administrator's, read as given"
_G_CODE = ("decides which code runs: update signing keys, a staged or kept app and its ready marker, the Linux launcher "
           "beside the executable that starts every other Angelo process (run only while C vouches for it: "
           "owned_paths.may_run refuses one a script wrote or replaced), the pinned agent runtime, Codex's config, Blender's preferences (enabled add-ons) and scripts folder, render-engine "
           "add-ons and game-engine plugins Angelo installs and their staging, other apps' MCP settings that start "
           "Angelo's server and their backups, and a settings import's backup and manifest, which decide what an "
           "Undo copies into the startup folders")
_G_SPEND = ("the connection and model a spend runs with: AI Enhance's (configure_enhancer, an AUDIT entry) and AI "
            "render's remembered account and model")
_G_RESTRICT = ("a restricting record: an entry holds something back (a chat bound to a worker's part file stays off "
               "Angelo's document); removing one widens what runs")
GRANT_STATE = {
    **dict.fromkeys(("external_cli_protocol.ENDPOINT_FILE", "engine_link_protocol.RECORD_FILE", "path:clients.json",
                     "path:keys", "path:mcp", "path:cli",
                     # Where a launched process signs in and keeps its account store (under path:mcp).
                     "external_places.NAME", "external_pairing.PAIRING_FILE", "external_pairing.PAIRING_SECRET_FILE"), _G_WHO),
    **dict.fromkeys(("always_allow.FILE", "always_allow.REVOKED", "path:session.json", "path:sessions",
                     "session_lease.FOLDER", "path:.lease"), _G_APPROVAL),
    **dict.fromkeys(("cache_affinity_secret.FILE", "fab_browser_profile_allocation.BINDING",
                     "fab_browser_profile_session_windows.BINDING", "checkpoint_seal.KEYS", "path:connections.json",
                     "path:connections", "path:auth.json", "path:.codex", "path:.claude",
                     "personal_endpoints.FILE",   # The person's own model servers: where a chat's requests go.
                     # A Gemini subscription's own Antigravity home in the account store, Angelo's mark of the
                     # personal sign-in made there, and the CLI settings Angelo writes there (deny rules that hold
                     # the agent's native tools back): antigravity_home, in Angelo's private folders.
                     "antigravity_home.MARK", "path:.gemini", "path:antigravity-cli",
                     "path:settings.json",
                     # Each live launch's own workspace and lock there (antigravity_workspaces): the settings
                     # trust that workspace and allow that launch's MCP server name only while its lock is held.
                     "path:workspaces", "path:launches"), _G_SIGNIN),   # The person's own model servers: where a chat's requests go.
    "fab_browser_profile_session_windows.OWNER_MARKER": ("the Windows Fab profile's generation marker must match "
                                                         "the private binding to reopen the signed-in profile"),
    "fab_browser_profile_finish_windows.FINISH_FILE": _G_SIGNIN,
    "fab_browser_profile_finish_windows.FINISH_STAGING_FILE": _G_RESTRICT,
    "path:distrusted_keys.json": _G_TRUST,
    **dict.fromkeys(("private_profile_registry.RETAINED_PROFILES", "private_profile_registry.LAST_GOOD",
                     "private_roots.USED_STORES",
                     "path:.local/state", "path:AppData/Local", "path:AppData/Roaming",
                     "path:Library/Application Support", "path:.config", "path:angelo", "path:state"), _G_PRIVATE),
    **dict.fromkeys(("team_org_policy.FILE", "managed_policy.LINUX_FILE", "path:managed-settings.json",
                     "path:managed-settings.d", "path:/Library/Managed Preferences"), _G_POLICY),
    **dict.fromkeys(("update_feed.KEYS_FILE", "release_manifest.KEYS_FILE", "path:linux_release_keys.json",
                     "release_manifest.MANIFEST_NAME", "release_manifest.SIGNATURE_NAME",
                     "update_flow.READY_FILE", "update_install.READY_FILE",
                     "engine_link_ui.SETTINGS_FILE", "path:update_keys.json",
                     "path:staged", "path:staging", "path:mount", "path:previous.app", "path:agent_runtime.json",
                     "path:config.toml", "path:userpref.blend", "path:config", "path:scripts", "path:addons",
                     "path:__init__.py", "path:project.godot", "path:angelo_link", "path:AngeloLink",
                     "path:com.hyperbond.angelo-link", "path:claude_desktop_config.json", "path:.claude.json",
                     "path:mcp.json", "path:angelo_mcp.py", "path:.cursor", "path:Claude", "path:Code", "path:User",
                     # External MCP settings & private ACP confinement patch for local coding harnesses.
                     "path:.dsh", "path:.qwen", "path:.minimax", "path:.kimi-code",
                     "path:profiles", "path:web", "path:cordis.patch.yml", "path:angelo-acp-patch.yml",
                     # Claude Desktop's Store (MSIX) build reads its config under its package's virtualized folder.
                     "path:Packages", "path:LocalCache"),
                    _G_CODE),
    "path:ai-enhance.json": _G_SPEND,
    **dict.fromkeys((
        "ai_render.FILE",
    ), _G_SPEND),
    **dict.fromkeys((
        "worker_routing.REGISTRY",
    ), _G_RESTRICT),
    **dict.fromkeys((
        "unreal_plugin/AngeloLink/Content/Python/angelo_link/link_client.RECORD_FILE",
        "path:Local",
        "path:.sock",
        "path:-cli-",
    ), _G_WHO),
    **dict.fromkeys((
        "settings_import.MANIFEST",
        "settings_import.BACKUP_FOLDER",
        "settings_import_apply.BACKUP_FOLDER",
        "path:.angelo-import-",
        "engine_link_assets.PLUGIN_STAGING",
        "unity_link_assets.ROOT",
        "path:.angelo-backup",
        "path:.import",
    ), _G_CODE),
    **dict.fromkeys((
        "state_paths.STATE_FOLDER",
        "state_paths.LEGACY_STATE_FOLDER",
        "storage.DATA_FOLDER",
        "storage.LEGACY_DATA_FOLDER",
        "path:Angelo",
        "private_families.FAB_BROWSER_PREFIX",
        "private_families.HEADLESS_PREFIX",
        "private_families.LEGACY_WORKER_PREFIX",
        "private_families.WORKER_PREFIX",
        "worker_process.PRIVATE_PREFIX",
        "private_roots.OWNER",
        "fab_browser_windows_store_setup.PRIVATE_LEAF",
    ), _G_PRIVATE),
    **dict.fromkeys((
        "checkpoint_seal.FOLDER",
        "checkpoint_seal.KEY",
        "path:-profile",
    ), _G_SIGNIN),
    **dict.fromkeys((
        "claude_managed.LINUX_FOLDER",
        "claude_managed.DOMAIN",
        "managed_policy.MAC_DIRECTORY",
        "team_org_policy.PENDING",
        "path:.plist",
    ), _G_POLICY),
    **dict.fromkeys((
        "conversations.TRASH",
    ), _G_APPROVAL),
    # 2.1.0 agent UX (v210-agent-ux): each written only in the person's own grant scope (grant_guard entries).
    "context_folder_grants.NAME": ("which folders of the person's a chat's agent may read, and which one it may write "
                                   "text files in (Folder as context, AUDIT entries); each grant is held in C too "
                                   "(grant_authority.CONTEXT_FOLDERS)"),
    "reviewed_scripts.NAME": ("standing approval: the scripts the person chose to Always run in a project, by digest; "
                              "each held in C too (grant_authority.REVIEWED_SCRIPTS)"),
    "project_rules.NAME": ("the person's standing rules and which project files' rules apply: what the agent is "
                           "told in every request; written only by the person's own save, Use or Don't use; what applies is held in C "
                           "(grant_authority.RULE_DECISIONS, GLOBAL_RULES)"),
    "project_folder_store.NAME": ("human-confirmed default project save folder and per-project overrides "
                                  "(project-folders.json); written only from the person's own file-browser pick "
                                  "(choose_default_project_folder, choose_project_folder: AUDIT) and mirrored into C's "
                                  "grant_authority.CONTEXT_FOLDERS and owned_paths.vouch_project_folder"),
    "places_store.STATE_FILE": ("human-confirmed startup project folders (places.json: Working, Renders, Exports, "
                                "References); persists approved folders and publishes recursive writable grant roots "
                                "to write_roots (places_store.apply_approved_places, angelo.places_pick_folder: AUDIT)"),
    "server_offload_prefs.CONFIG_FILENAME": (
        "human-confirmed remote angelo-server offload endpoint settings (compute_server.json: url, enabled, "
        "default_offload); written only via angelo.server_offload_config / configure_compute_server (AUDIT)"),
    **dict.fromkeys(("voice_dictate.DICTATE_HELPER_WIN", "path:.angelo_release_runtime"), _G_CODE),
    # The motion folder (motion_install.root; doc/angelo/ai_motion.rst): the private runtime's interpreter, packages
    # and pinned archives, the workers it runs, the models it loads, which pack is installed and with which licences
    # accepted, and the CA bundle its pip trusts: together they decide what code the motion worker runs. Scripts never
    # write there (script_confinement_blender.app_folders: write-only to Angelo's own code, named for C at startup).
    **dict.fromkeys(("motion_install.MANIFEST", "motion_engine.WORKER_DIR", "path:motion", "path:runtime",
                     "path:python", "path:python.exe", "path:python3", "path:python3.12", "path:lib", "path:Lib",
                     "path:site-packages", "path:installed.txt", "path:wheels", "path:python.tar.gz",
                     "path:package.tar.gz", "path:%s-py312-%s", "path:%s-%s", "path:motion_worker",
                     "path:motionbricks_pose.py", "path:models--", "path:snapshots", "path:refs", "path:main",
                     "path:github", "path:hf-home", "path:ca-bundle.pem",
                     "motion_ggml.GGML_MANIFEST", "motion_ggml.GGML_INSTALL_RECORD", "path:ggml",
                     "path:ggml.staging.%s", "path:ggml.backup.%s"), _G_CODE),
}

_N_WORK = ("the person's own work and its history: chats, their index, search, drafts and references, goals, "
           "snapshots and their store, recoveries, jobs and outputs, flows, Media Studio's and the Library's items, "
           "and the provider threads a chat continues; no permission")
_N_UI = ("interface state that changes no permission: the welcome, hints, teaching, workspace mode, the asset shelf, "
         "engine suggestions, recent files, the render device, theme and presets, and Media Studio's Asset Browser "
         "copy with its catalog")
_N_SCRATCH = ("a working copy or temporary name of Angelo's own, created exclusively and renamed over its final file "
              "(whose own name is judged) or removed after use: atomic writes, downloads, staging, previews, checks, "
              "and unique-name templates")
_N_RECORD = ("records Angelo keeps about its own processes: crash reports, update progress and results, usage and "
             "telemetry, audit logs, carry-over notes and markers, locks, process IDs and logs, an import's Undo "
             "record, a custom endpoint's model metadata, a child Blender's scratch home")
NOT_GRANT_STATE = {
    "path:opencode": "a private ACP session working folder. The executable comes only from cli_runtime.chosen or discovery.",
    "path:base_meshes": ("local cache of SHA-256-verified CC0 Human Base Meshes downloaded on demand from "
                         "downloads.angelo.studio (base_mesh_downloads); scripts cannot write there (fixed_folders)"),
    "path:components": ("local cache of SHA-256-verified optional UI language packs and Cycles GPU kernel packs "
                        "downloaded on demand from downloads.angelo.studio (component_packs_download); scripts cannot write there (fixed_folders)"),
    **dict.fromkeys(("external_pairing.AUDIT_FILE", "external_pairing.PAIRING_LOCK", "external_clients.CLIENTS_LOCK"), _N_RECORD),
    **dict.fromkeys(("path:angelo-server-jobs-", "path:angelo-sw-", "path:job-", "path:angelo-verify-",
                     "path:angelo-dwg-", "path:angelo-blockout-",
                     "path:angelo-blockout-exr-", "path:angelo-codex-profile-",
                     "path:angelo_live_param_sync_", "path:_headless_preview", "path:_observations",
                     "path:session-", "path:.angelo-stl-", "path:.angelo-tmp-",
                     "path:angelo_udim_spill_", "path:.zst", "path:offload_scene.blend",
                     "path:.angelo_bake_tiles_", "path:.angelo_dl_", "path:_uploads",
                     "path:.angelo_asm_", "path:.angelo_cas_", "path:.angelo_cat_", "path:.angelo_cfg_",
                     "path:.angelo_farm_", "path:.angelo_ff_", "path:.angelo_fm_", "path:.angelo_fs_",
                     "path:.angelo_hl_", "path:.angelo_list_", "path:.angelo_mux_", "path:.angelo_qa_base_",
                     "path:.angelo_up_", "path:angelo_file_txn_", "path:angelo_py_txn_",
                     "path:bak_", "path:cohort_", "path:job_", "path:track_", "path:worker_",
                     "path:checkpoint.blend", "path:checkpoint.blend.tmp", "path:manifest.json.tmp",
                     "path:.meta.json", "path:.probe.json"), _N_SCRATCH),
    **dict.fromkeys(("path:.angelo_batch_cache.json", "path:.angelo_wedge_cache.json",
                     "bake_maps_dirty.DIRTY_LEDGER_FILENAME", "path:agent-macros", "path:.angelo",
                     "path:.angelo_qa_baseline.json",
                     "path:foliage_library", "path:cache", "path:fur_runtime", "path:procedural",
                     "path:_calibration", "path:_cas_chunks", "path:_conform", "path:_frame_store",
                     "path:_obs", "path:_parked", "path:_shader_cache",
                     "path:angelo_cas_chunks", "path:angelo_frame_store",
                     "path:audio", "path:cas", "path:cas_chunks", "path:chunks", "path:commits",
                     "path:cuda", "path:frame_store", "path:gl", "path:history", "path:mesa",
                     "path:metal", "path:mux", "path:objects", "path:optix", "path:refs.json",
                     "path:video"), _N_WORK),
    # Each chat's own folder (chat_workspace): its working files and the record of the one move out of the folder
    # every chat shared before 2.2.0. Which folder a chat's scripts reach is C's, from the run's call key; nothing here
    # widens it. The record only says which earlier-workspace folder a card opens, and only one named
    # <state>/earlier-workspace[-N] counts; a script can't reach any of them (inside the private state folder).
    **dict.fromkeys(("chat_workspace.PARENT", "chat_workspace.LEGACY", "chat_workspace.EARLIER",
                     "chat_workspace.MOVE_PROGRESS", "chat_workspace.MOVE_RECORD", "path:%s-%d",
                     "chat_workspace_retention.KEPT_FOR_DOCUMENT", "path:.pending"),
                    "a chat's own working files, the providers' working directory, the files moved out of the folder "
                    "every chat shared before 2.2.0, the record of that move, and the sibling keep/pending markers "
                    "retaining a chat workspace linked from a saved Blender document: they grant nothing"),
    "path:.%s.%s": _N_SCRATCH,
    **dict.fromkeys(("model_catalog_feed.CACHE_FILE", "model_catalog_feed.STATE_FILE"),
                    "Ed25519-signed remote model catalog cache and monotonic anti-rollback sequence state verified "
                    "against shipped public keys; grants no account, permission or write root"),
    "path:checkpoint-policy.json": ("the person's snapshot capture and retention settings: how much of their own "
                                    "history Angelo keeps; saved only when a human confirms (checkpoint_policy.save, "
                                    "user_confirmed) and never on a model's behalf; no permission"),
    "custom_shelves_store.SHELVES_FILE": (
        "declarative JSON of user custom shelves & 8-slot radial pie menu (custom_shelves.json): validated against "
        "a closed allowlist of safe non-grant scene/card operators; grants nothing and executes no scripts"),
    "antigravity_home.FAMILY": ("the folder in the account store that holds each Gemini subscription connection's "
                                "folder: it grants nothing itself; the sign-in mark and the CLI settings inside are "
                                "judged by their own names (antigravity_home.MARK, path:settings.json)"),   # antigravity_home._staged_write: a unique staged name renamed over its file.
    "path:%s.retry": ("a note of the Gemini subscription homes Angelo could not remove yet or no longer trusts "
                      "(antigravity_home.retire, refuse): it only names generations to delete or refuse, so it can "
                      "only take a sign-in away, never widen anything"),
    "path:settings.lock": ("the lock every Angelo process takes while it rewrites a Gemini subscription home's "
                           "settings for its live launches (antigravity_workspaces): an empty file only locked, never "
                           "read or written, so launches starting and ending take turns"),
    "path:%s.lock": ("the Gemini subscription connection's fence (antigravity_home.fence): an empty file only locked, "
                     "never read or written, so every Angelo process takes turns deciding which sign-in is in use"),
    "fab_browser_profile_allocation.UNFINISHED": ("a one-byte note in the account store that the last quit erased a Fab "
                                                  "sign-in the person had open; read and removed once at the next "
                                                  "launch to say so; grants nothing and holds no sign-in data"),
    "path:scratch-": ("the UID-specific Fab fallback directory's name fragment. File tools protect it through "
                      "the enclosing Fab browser prefix, and its private directory proof is required before use."),
    "path:reported": ("the name an other MCP app gave for itself in its handshake (external_clients.record_reported), "
                      "shown on its card row only: never read to connect, key or allow anything; widens nothing"),
    "new_chat_model.FILE_NAME": ("the person's latest explicit model choice per connection for new chats "
                                 "(new-chat-model.json): validated against the connection's live offered catalog; "
                                 "grants no account, permission or spend authority"),
    "document_continuity.FILE_NAME": ("bounded ledger of Angelo's own verified .blend saves (document-saves.json, "
                                      "keyed by hashed canonical path and document id): distinguishes multi-chat "
                                      "Blender atomic-save inode rotation from external file replacement; grants "
                                      "no account, permission, script consent, or write root"),
    "document_continuity.LOCK_FILE": ("cross-process advisory lock file (document-saves.lock) serializing "
                                      "document-saves.json updates; holds no data and grants nothing"),
    "third_party_mcp.DISMISSED_FILENAME": ("which detected third-party Blender MCP add-ons the person has already "
                                           "dismissed the one-time notice for (third_party_mcp.save_dismissed): only "
                                           "suppresses the corner warning card, never grants access or modifies add-ons"),
    "strict_protection.FILE": ("the person's Strict script protection choice, saved at once beside the preferences so "
                               "a crash can't lose it: read only to turn protection ON at start (On from either "
                               "wins), never to turn it off; it widens nothing"),
    "markup_store.DRAFT": ("an unsent markup of a chat's picture (marks, comments, instructions) in the chat's own "
                           "pictures folder: grants nothing; a script that edits it only changes what the person sees"),
    "markup_store.SENT": ("a sent markup, frozen with its message: a record of what the person sent, never read to allow "
                          "anything"),
    "session_page.STOPPED_FILE": ("the conversations whose live session page the person stopped sharing: it can only "
                                  "withhold a read-only page on this computer, never grant a script, a file or a "
                                  "consent; a script that edits it only shows or hides that page"),
    **dict.fromkeys(("linux_apps_menu.DESKTOP_ID", "path:applications", "path:share"),
                    "the person's apps-menu entry (~/.local/share/applications/angelo.desktop): Angelo only reads it to "
                    "offer the apps menu or to see that the entry is stale, and writes it only through upstream's "
                    "registration script in a child it starts (angelo -r); it grants Angelo's scripts nothing. The "
                    "folder is also a session startup place, which the confinement refuses to scripts "
                    "(script_confinement_startup.linux_session_startup)"),
    "path:writable-paths": "where 2.0.0 betas kept C's record of where Angelo's code may write: C removes the file "
                           "when Python names it at startup and never writes it (the record lives in the process "
                           "only); it gives a script nothing",
    **dict.fromkeys((
        "carry_over_records.CHAT_LIST", "checkpoint_pack_pending.SUFFIX", "checkpoint_scene_map.SUFFIX", "checkpoint_seal.CUTOFF",
        "checkpoint_timeline.NAME", "conversation_search.NAME", "conversations.ENTRY", "job_store.FILE_NAME",
        "snapshot_ingest.SCENE", "snapshot_store.INDEX_NAME", "snapshot_store.PACKS_NAME",
        "snapshot_store.STORE_NAME", "splash_setup.SCENE_CHATS", "runtime_threads.FILE",
        "codex_bases.FILE", "draft_overflow.FILE_NAME", "clipboard_image.FILE_NAME", "path:conversations.json", "path:checkpoint.json", "path:checkpoints", "path:recoveries", "path:references",
        "path:goals.json", "path:job-state.json", "path:flow-recipes", "path:folders", "path:media-studio",
        "path:outputs", "studio_state.STOP_FILE", "studio_claims.CLAIM_FILE", "fal_video.PUBLISHED_FILE", "path:assets", "path:library", "path:index", "path:index.json", "path:thumbs", "path:files",
        "path:images", "path:models", "path:model.glb", "path:thumb.webp", "path:workspace", "path:pending",
        "path:collaborators", "path:scene.blend", "path:scene.blend@", "path:part.blend", "path:parallel",
        "path:external",   # <state>/parallel/external/: isolated background part copies for external MCP part workers.
        "path:catalogs", "path:batch.json", "path:results.json", "path:enhancer", "path:download",
        "path:download.bin", "path:fab", "path:receipt.json", "path:meta", "path:downloads", "path:angelo-downloads",
        "path:-wal",
    ), _N_WORK),
    **dict.fromkeys((
        "intro.STATE_FILE", "chat_hint.FILE", "learn_option.NAME", "media_shelf.FILE", "engine_suggest.FILE_NAME",
        "version_carry_over.RENDER_DEVICE", "settings_import.GPU_STARTUP_RECORD", "studio_assets.CATS_FILE",
        "studio_assets.MANIFEST", "studio_assets.REGISTRATION", "studio_assets.WRITTEN_NAMES", "studio_assets.LOCK",
        "path:workspace-mode.json", "path:recent-files.txt", "path:Angelo theme.xml", "path:presets",
        "path:interface_theme",
    ), _N_UI),
    **dict.fromkeys((
        "crash_flow.LAST_REPORT_FILE", "crash_state.STATE_FILE", "update_state.STATE_FILE",
        "update_install.RESULT_FILE", "update_install.LOCK_DIR", "update_delta.MANIFEST", "team_usage_buffer.FILE",
        "team_usage_buffer.LOCK", "team_lock.LOCK_NAME", "team_refresh_marks.NAME", "team_refresh_marks.HOLDER",
        "team_ended_files.ENDED_DIR", "path:.%s.%d.%s.tmp", "team_store_fence.INDOUBT_PREFIX",
        "snapshot_store.LOCK_NAME", "version_carry_over.LOCK", "version_carry_over.NOTE_NAME",
        "data_migration.NOTE_NAME", "moved_state_notice.NOTE_NAME", "moved_state_notice.RECORD",
        "state_migration.NOTE_NAME", "state_migration.MARKER", "state_paths.CARRY_OVER_RECORD",
        "session_kept.OWED", "session_kept.INDEX_LOCK", "fab_browser_diagnostics.NAME",
        "fab_browser_profile_allocation.PROFILE_LOCK", "fab_browser_profile_session_windows.PROFILE_LOCK",
        "endpoint_catalog.FILE_NAME",
        # Every GUI Angelo's flock on its state folder, with its pid, start time and hidden session id: the person's
        # launch signals that pid only while it is still that very process (headless_window_lock); grants nothing.
        "headless_window_lock.LOCK",
        # Parallel external-subagent part worker PID owner-marker (<state>/parallel/external/<run>/owner.json),
        # checked only to avoid reaping another live Angelo process's scratch worker folder; grants nothing.
        "external_parts_fs._OWNER_FILE",
        # The hidden session's answers beside it (headless_window_handover): whether its app accepted the launcher's
        # show, and what a relayed decline did. A false "accepted" only withholds a forced end from that session
        # (it then ends with its pipe or its cap); a false decline outcome changes only the app's reply. Grants nothing.
        "path:hidden-handover-%s", "path:hidden-decline-%s-%s",
        # The decision's own temporary beside it (per process and thread), hard-linked into place, then removed.
        "path:.%d.%d.tmp",
        "path:audit.jsonl", "path:bake.log", "path:child.log",
        "path:convert-failed.log", "path:failed.log", "path:worker.log", "path:writer.log", "path:performance.json",
        "path:usage.json", "path:updates.json", "path:updates", "path:previous.txt", "path:previous",
        # Linux: the fallback's kept folder and note as Angelo chose them; cleanup removes only what it names.
        "update_flow.RECOVERY_FILE",
        "path:connections.lock", "personal_endpoints.LOCK", "path:pycache", "path:tmp", "path:home", "path:datafiles", "path:extensions",
        "path:.gdignore", "path:README.txt",
    ), _N_RECORD),
    **dict.fromkeys((
        "checkpoint_capture_pins._NAMESPACE",
        "checkpoint_pack_pending.FOLDER",
        "checkpoint_scene_map.FOLDER",
        "path:recovered-",
        "studios/airflow/spec.FLOW_VIEW_OBJ_PREFIX",
        "studios/tailor/spec.FINISHED_VIEW_MOD_NAME",
        "studios/tailor/spec.FINISHED_VIEW_NG_PREFIX",
        "studios/tailor/spec.FINISHED_VIEW_SOLIDIFY_NAME",
        "worker_paths.CHAT_ID",
        "worker_pool.SCRATCH",
        "worker_process.STATE",
        "path:asset",
        "path:image",
        "path:item",
        "path:preview",
    ), _N_WORK),
    **dict.fromkeys((
        "studio_assets.FOLDER",
        "semantic_asset_index.SEMANTIC_INDEX_DB",
        "review_pins.REVIEW_PINS_FILE",
    ), _N_UI),
    **dict.fromkeys((
        "carry_over_links.RELINKING",
        "carry_over_moves.CARRYING",
        "moved_state_notice.SHOWN_MARKER",
        "version_carry_over.NOTE_SEEN",
        "version_carry_over.KEPT_PREFIX",
        "version_carry_over.RECORD",
        "pycache_retention.LAST_USED",
        "worker_crash_evidence.TEMP",
    ), _N_RECORD),
    **dict.fromkeys((
        "private_roots.SCRATCH",
        "library_agent.PREVIEW_FOLDER",
        "stage_bundle_folder.PREFIX",
        "job_outputs.STAGING_PREFIX",
        "job_render_child.PREFIX",
        "path:clients.",
        "path:.connections-",
        "path:.personal-endpoints-",
        "path:.retained-",
        "path:.goals-",
        "path:.performance-",
        "path:.usage-",
        "path:.receipt-",
        "path:.download-",
        "path:.fab-owner-",
        "path:.fab-metadata-",
        "path:.convert-",
        "path:.angelo-link-",
        "path:.angelo-web-",
        "path:angelo-assets-",
        "path:angelo-endpoint-check-",
        "endpoint_catalog.LISTING_PREFIX",   # A catalog listing's empty CODEX_HOME, removed after it.
        "runtime_listing.LISTING_PREFIX",   # The same prefix where it is defined (the start check reads it).
        "path:angelo-library-",
        "path:angelo-link-live-",
        "path:angelo-merge-check-",
        "path:check.blend",   # The merge check's own copy, in its angelo-merge-check- folder.
        "path:sound-%s.flac",   # A worker's sound written again by the merge, staged in a folder of its own, then packed.
        "path:angelo-preflight-",
        "path:angelo-team-",
        "path:angelo-worker-%s-%s",
        "path:image-",
        "path:-preview.png",
        "path:.carry-%d.tmp",
        "path:%d%s",
        "path:%d-%s-%s",
        "path:%s (%d)",
        "path:%s-%d%s",
        "path:%s%.*d%s%s",
        "path:%s.%d.tmp",
        "path:%s.%s-%d.unreadable",
        "path:%s.%s.tmp",
        "path:%s.damaged-%d",
        "path:.%d.tmp",
        "path:.%s.%d.part",
        "path:.%s.%s.tmp",
        "path:.%s.tmp",
        "path:angelo_preset_",
        "path:angelo-policy-fetch-",
        "path:.angelo-write-probe-",
        "path:.angelo-export-",
    ), _N_SCRATCH),
    "path:%s.%s%s.unreadable": ("a rules file this build could not read, moved aside under a time stamp (project_rules): "
                                "never read again, so it decides nothing"),
    **dict.fromkeys(("path:%s.setup.lock", "path:motion_runtime_%s-%s.lock"),
                    "a motion setup's lock (motion_setup, motion_runtime): it only keeps two Angelo windows from "
                    "installing the same pack at once; a forged one makes the card say another window is downloading"),
    "path:NOTICE-%s.txt": ("a model licence's notice text, written beside the models because the licence asks for it "
                           "(motion_install): read by people, never by Angelo"),
    **dict.fromkeys(("path:clips", "path:.npz"),
                    "a generated motion clip the worker wrote (motion_clip): numbers read with allow_pickle off, "
                    "checked and retargeted; it decides no permission and runs no code"),
    # Unreal 5.9 render engine (doc/angelo/unreal_render.rst): owner-only (0700) temporary scratch host workspace
    # created per session and removed when the local AgentEditor worker stops; grants nothing.
    **dict.fromkeys((
        "unreal_render_io.SCRATCH_PREFIX",
        "path:AngeloRenderHost.uproject",
        "path:Config",
        "path:Content",
        "path:DefaultEngine.ini",
        "path:Python",
        "path:ddc",
        "path:scene_state.json",
        "path:bridge_cmd.json",
        "path:bridge_result.json",
    ), _N_SCRATCH),
    "path:agent_editor.log": ("Unreal Engine 5.9 AgentEditor worker log written inside the temporary ang_ue_ scratch "
                              "workspace, read only for error diagnostics and removed when the worker stops; grants nothing"),
    **dict.fromkeys(("path:angelo-ggml-", "path:constraints.json", "path:seg_%d.glb", "path:seg_%d",
                     "path:root_positions.f32", "path:local_rotations_xyzw.f32", "path:.part.",
                     "path:.angelo_asm_", "path:.angelo_cas_", "path:.angelo_cat_", "path:.angelo_cfg_",
                     "path:.angelo_farm_", "path:.angelo_ff_", "path:.angelo_fm_", "path:.angelo_fs_",
                     "path:.angelo_hl_", "path:.angelo_list_", "path:.angelo_mux_", "path:.angelo_qa_base_",
                     "path:.angelo_up_", "path:.bin", "path:angelo_file_txn_", "path:angelo_py_txn_",
                     "path:angelo-dictate-", "path:capture.wav", "path:checkpoint.blend.tmp",
                     "path:manifest.json.tmp", "path:preview.glb.tmp", "path:preview_report.json.tmp",
                     "path:cohort_", "path:job_", "path:worker_",
                     "path:.corrupt.", "path:.pose_lib_"), _N_SCRATCH),
    **dict.fromkeys(("path:.angelo_qa_baseline.json", "path:Angelo Foundation", "path:LC_MESSAGES",
                     "path:blender.mo", "path:locale", "path:locales", "path:cycles", "path:cycles/",
                     "path:.installed", "path:.staging", "path:.zip", "path:bak_", "path:ext_",
                     "path:mocap", "path:_cas_chunks", "path:angelo_cas_chunks", "path:cas_chunks",
                     "path:chunks", "path:_frame_store", "path:angelo_frame_store", "path:frame_store",
                     "path:objects", "path:.meta.json", "path:_conform", "path:audio", "path:cas",
                     "path:commits", "path:history", "path:mux", "path:refs.json", "path:track_",
                     "path:video", "path:.probe.json", "path:_calibration", "path:_obs", "path:_parked",
                     "path:_shader_cache", "path:cuda", "path:gl", "path:mesa", "path:metal", "path:optix",
                     "path:checkpoint.blend", "path:preview.glb", "path:preview_report.json",
                     "studios/pose_library/store.LIBRARY_FILE",
                     "studios/sim_cache/store.MANIFEST_NAME"), _N_WORK),
}

_X_NOT_FILE = ("not a file: an operator, tool, message, schema, host, URL, regular expression, data-block, setting or "
               "message-frame name")
_X_OUTPUT = ("a name or suffix for a file the person's own render, export, import or check makes (or its working "
             "copy), or a project file a game or web export writes")
_X_SUFFIX = "a bare file suffix: the file it ends is judged by its own name or folder"
_X_SHIPPED = ("shipped read-only inside the app: Angelo's own code and helpers, fonts, images, catalogs and their "
              "folders")
_X_OS_STARTUP = ("the operating system's own login and autostart locations (LaunchAgents, the Windows Startup "
                 "folder, XDG autostart, systemd user units), which the agent-script confinement makes read-only to "
                 "scripts (script_confinement_startup.os_startup): not Angelo's state")
_X_AUDIO_CONFIG = ("the audio stack's per-user configuration (ALSA, OpenAL Soft, PulseAudio, PipeWire, JACK), read by "
                   "those libraries when a sound device opens and made read-only to agent scripts with the startup "
                   "locations (script_confinement_startup.os_startup; break-it-confine-fixes-b31e34840ca MUST-3): "
                   "another program's files, never written by Angelo, not Angelo's state")
_X_OTHER = "another program's own files or a system location Angelo only reads or runs"
_X_PATH_RULE = "a name only given to a path rule (where a file would go), never opened, made or written"
_FAB_CHROME_PROBE = "fab_browser_profile_session_windows.WindowsProfileLease._inactive_observation"
NOT_STATE = {
    "openpbr_spec.POM_GROUP_PREFIX": _X_NOT_FILE,
    "studios/parametric_character/coupled_cascade.HAIR_HUE_NODE_NAME": _X_NOT_FILE,
    "studios/parametric_character/spec.SECONDARY_CHAIN_BONE_PREFIX": _X_NOT_FILE,
    "path:angelo-gc-4view-": "ephemeral TemporaryDirectory prefix for rendering 4-view Hair Guide Cage tiles before PNG assembly; no grant state",
    **dict.fromkeys(("path:.bphys", "path:angelo-ipc-cache", "path:blendcache_",
                     "path:angelo-jolt-cache", "path:_jolt", "path:_000001_00.bphys"),
                    "Blender point-cache .bphys file suffix/folder written under require_write_path for Exact IPC / Jolt baking; no grant state"),
    **dict.fromkeys(("animator_tools_math.REPATH_CURVE_PREFIX", "animator_tools_math.TEMP_PIVOT_PREFIX",
                     "animator_pivot_session.COLLECTION_PREFIX", "animator_pivot_session.CON_LOC_NAME",
                     "animator_pivot_session.CON_ROT_NAME", "animator_pivot_session.OUT_LOC_NAME",
                     "animator_pivot_session.OUT_ROT_NAME",
                     "animator_pack_spec.SPACE_CONSTRAINT_PREFIX", "external_mcp_tools.CATALOG_TOOL_NAME",
                     "garment_pattern_graph_spec.SNAPSHOT_SK_PREFIX", "jewelry_ui_actions._STUDIO_PREFIX",
                     "motion_combo_timeline.NLA_TRACK_NAME", "motion_preview_rig.DEFAULT_NAME",
                     "hand_motion_spec.HAND_TRACK_PREFIX", "hand_motion_spec.WRIST_TRACK_PREFIX",
                     "review_provenance.PROVENANCE_PNG_KEY",
                     "anime_npr_shader_group.NPR_GROUP_NAME", "fracture_damage_presets.HELPER_PREFIX",
                     "fracture_damage_presets.MODIFIER_NAME", "fracture_damage_presets.SOLIDIFY_MODIFIER_NAME",
                     "fracture_damage_presets.TOP_NODE_GROUP_NAME", "fracture_damage_presets.WEIGHTED_NORMAL_MODIFIER_NAME",
                     "garment_textile_ops.SHEER_ATTR_NAME", "hair_strip_uv_ops_helpers._FLOW_CHECKER_MAT_NAME",
                     "ref_sandbox_spec.REF_LIGHT_PREFIX", "ref_sandbox_custom.UPLOAD_FILTER_GLOB", "v330_commit_scene_hooks._ASM_PREFIX",
                     "v330_texture_bake_ops._TEMP_MAT_NAME", "v330_texture_bake_ops._TEMP_NODE_NAME",
                     "v330_tools_registry.CATALOG_SEARCH_NAME",
                     "cloth_to_bones.SPRING_PREFIX",
                     "studios/gsplat_rig/spec.RIG_MODIFIER_NAME",
                     "studios/gsplat_rig/spec.RIG_NODE_GROUP_PREFIX",
                     "studios/cornea_eye/node_groups.CORE_GROUP_NAME",
                     "studios/cornea_eye/node_groups.REFRACT_GROUP_NAME",
                     "studios/cornea_eye/node_groups.SHADE_GROUP_NAME",
                     "studios/cornea_eye/node_groups.FRAME_OBJ_GROUP_NAME",
                     "studios/cornea_eye/node_groups.FRAME_UV_GROUP_NAME",
                     "studios/painterly_foliage/spec.MODIFIER_NAME",
                     "studios/painterly_foliage/spec.GN_TREE_PREFIX",
                     "studios/painterly_foliage/spec.META_KEY",
                     "studios/body_jiggle/spec.JIGGLE_MODIFIER_NAME",
                     "studios/body_jiggle/spec.JIGGLE_NODE_GROUP_NAME",
                     "studios/body_jiggle/spec.JIGGLE_LAYER_NAME",
                     "studios/body_jiggle/spec.JIGGLE_BASE_LAYER_NAME",
                     "studios/body_jiggle/spec.JIGGLE_MESH_ACTION_SUFFIX",
                     "studios/body_jiggle/spec.JIGGLE_COLLECTION_SUFFIX",
                     "studios/body_jiggle/spec.JIGGLE_EMPTY_PREFIX",
                     "studios/body_jiggle/spec.JIGGLE_BACKUP_ATTR",
                     "studios/body_jiggle/spec.JIGGLE_SETUP_UID_PROP",
                     "studios/body_jiggle/spec.JIGGLE_MESH_UID_PROP",
                     "studios/treegen/builder.COLLECTION_NAME",
                     "studios/crowd_studio/spec.CROWD_MODIFIER_NAME",
                     "studios/crowd_studio/spec.CROWD_NODE_GROUP_PREFIX",
                     "studios/crowd_studio/spec.CROWD_BANK_PREFIX"), _X_NOT_FILE),
    **dict.fromkeys(("gpu_sim_native_bridge._LIB_PATH", "deformable_native_ctypes._LIB_PATH",
                     "jolt_physics_ctypes._LIB_PATH",
                     "studios/treegen/native._LIB_PATH",
                     "server_pool_worker.HEADLESS_SCRIPT",
                     "component_packs_manifest.DEFAULT_MANIFEST_PATH", "fracture_damage_presets.ASSET_REL_PATH",
                     "path:Helpers", "path:agent-runtime", "path:/opt/angelo",
                     "path:occt", "path:libangelo_occt.dylib",
                     "path:release", "device_budget_eval.PROFILES_DIR"), _X_SHIPPED),
    **dict.fromkeys(("path:/dev/dri", "path:/dev/nvidia0", "path:/Volumes", "path:/etc", "path:/var", "path:/home",
                     "path:/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter",
                     "path:/proc/self/status", "path:vulkan-1.dll",
                     "path:C:/ProgramData/chocolatey/bin", "path:C:/ffmpeg/bin", "path:ffmpeg",
                     "path:whisper", "path:whisper.cpp", "path:mediapipe"), _X_OTHER),
    "path::memory:": "SQLite in-memory database URI for read-only GeoPackage deserialization, no file on disk",
    **dict.fromkeys((
        "path:.cs", "path:.exr", "path:.gd", "path:.ue.json", "path:AngeloAsset_",
        "path:_BOM.csv", "path:_asset.json", "path:_impostor_", "path:_live.glb", "path:_processed.glb",
        "path:_processed.usda", "path:_stage.usda", "path:angelo_asset_",
        "path:batch_report.json",
        "path:converted.dxf", "path:frame_", "path:game_preflight_report.json",
        "path:guide_", "path:%s_%s.png", "path:manifest.json", "path:raw_", "path:tile_", "path:wb_", "path:wedge_dag_",
        "v300_commit_helpers.DEEP_EXR_CAMERA_CHAN_NAME", "v300_commit_helpers.DEEP_EXR_MANIFEST_NAME",
        "path:Angelo_Exports", "path:blendcache_jolt", "path:.checkpoint.json", "path:.csv", "path:.md", "path:.provenance.json",
        "path:.vrm", "path:.vrma", "path:LICENSE.md", "path:image.png", "path:tex_", "path:in", "path:input.dwg", "path:input.dxf",
        "path:out", "path:shot", "path:stage.glb",
        "path:.angelo_exp_", "path:.i2pbr_", "path:.json.tmp", "path:.mtl", "path:.mtlx.tmp",
        "path:.m4a", "path:.txt", "path:AngeloHairVRChatSetup.cs", "path:_ORM.png",
        "path:_angelo_hair_manifest.json", "path:_colorways", "path:_colorways.json",
        "path:_hm_manifest.json", "path:_hm_maps", "path:_mtlx", "path:_triptych.png",
        "path:_vrchat", "path:angelo_hair_triptych_", "path:angelo_mtlx_manifest.json", "path:textures",
        # v4.0.0 VDB sequences, VAT/Flipbook/Live Link v2 exports, FF&E schedules, 360 takes & foot contact runtimes.
        "path:.vdb", "path:_Flipbook_", "path:_VAT_Nrm", "path:_VAT_Pos", "path:_flipbook.json",
        "path:_livelink_v2_", "path:_vat_manifest.json", "path:angelo_ffe_room_schedule.csv",
        "path:angelo_ffe_room_schedule.json", "path:angelo_vat.gdshader", "path:angelo_vat.glsl",
        "path:angelo_vat_decode.hlsl", "path:design_takes_360.html", "path:design_takes_360.json", "path:x",
        "path:_4dgs_manifest.json",
        "path:_f",
        "path:angelo_cornea_eye_export",
        "path:.angelo_fc_", "path:angelo_foot_contact_manifest.json", "path:AngeloFootContactDeformer.cs",
        "path:angelo_foot_contact_deformer.gd", "path:AngeloFootContactDeformer.h",
        "path:AngeloFootContactDeformer.cpp", "path:angelo_foot_contact_threejs.js",
        # v4.0.0 Director Take Review & A/B Comparison Sheet written beside batch-rendered takes.
        "takes_review.REVIEW_HTML_NAME", "takes_review.REVIEW_JSON_NAME", "path:.angelo_review_",
        # v4.0.0 Procedural Crowd Studio export artifacts (under caller-chosen output_dir / require_write_path).
        "studios/crowd_studio/spec.CROWD_EXPORT_MANIFEST",
        "path:.angelo_crowd_bak_", "path:prev", "path:actors", "path:agents.csv", "path:shaders", "path:tracks.bin",
        "path:angelo_crowd_vat.gdshader", "path:angelo_crowd_vat.glsl", "path:angelo_crowd_vat.hlsl",
    ), _X_OUTPUT),
    "rig_twist_pose.NAME": "the name of a constraint it puts on the person's armature (the posing twist limit), no file",
    "rig_auto_limits.NAME": "the name of a bone joint-limit constraint put on the person's armature, no file",
    **dict.fromkeys(("path:agent-runtime-release.json", "path:deformable_opt_2026_12_08.npz",
                     "hand_motion_bank.ASSETS_DIR", "hand_motion_bank.BANK_PATH",
                     "hand_motion_bank.CATALOG_PATH", "hand_motion_bank.LICENSE_PATH",
                     "hand_motion_bank.NOTICE_PATH", "path:handcraft_LICENSE.txt",
                     "path:handcraft_NOTICE.txt", "path:handcraft_catalog.json",
                     "path:handcraft_motion_bank.npz",
                     "path:gnm_head", "path:gnm_head.npz", "path:gnm_openxr_head.npz",
                     "rig_transfer_studio_donor._STUDIO_BLEND"), _X_SHIPPED),
    **dict.fromkeys(("path:.angelo_csv_", "path:.angelo_glb_", "path:.angelo_abc_",
                     "path:.abc", "path:.angelo_rb_"), _X_OUTPUT),
    **dict.fromkeys(("path:/proc/sys/kernel/osrelease", "path:Codex", "path:OpenAI", "path:managed_config.toml",
                     "path:requirements.toml", "path:settings.local.json", "policy_claude.MDM_DOMAIN",
                     "policy_claude.MDM_FOLDER", "policy_claude.SERVER_MANAGED", "policy_claude.WSL_SYSTEM",
                     "policy_sources.CLOUD_CACHE", "policy_sources.MDM_DOMAIN", "policy_sources.UNIX_SYSTEM"),
                    _X_OTHER),
    **dict.fromkeys(("garment_studio_spec.UV_METRIC_NAME", "garment_studio_spec.UV_PACKED_NAME"),
                    "Blender mesh UV layer names (UVMap and UVMap_Packed) on authored garments, no file"),
    "bake_maps_held.OWNER_PREFIX": ("the ID property key earlier builds marked a bake's held image or node with; a "
                                    "bake removes it from a proven live ID, no file"),
    "bake_maps_aov.AOV_PREFIX": "internal Cycles shader AOV name prefix for multi-AOV PBR baking, no file",
    "hair_sculpt_spec_visuals.OUTLINE_MOD_NAME": "Blender Solidify modifier name on stylized hair locks, no file",
    **dict.fromkeys(("magnific_models.API_HOST", "magnific_models.TEAM_GATEWAY_PATH",
                     "scenario_models.SERVICE_HOST", "scenario_models.TEAM_GATEWAY_PATH"),
                    "provider HTTPS hostnames and team gateway URL paths, never local files"),
    **dict.fromkeys(("path:.spec_renders", "path:_", "path:_warmup.png", "path:audit_spec.json",
                     "path:benchmark_spec_run.png", "path:cel_", "path:cel_outlined_", "path:clay_",
                     "path:crown_", "path:crown_parting_closeup.png", "path:cum_", "path:det_",
                     "path:exploded_6_layers_assembly.png", "path:exploded_6_layers_isolated.png",
                     "path:five_view_comparison.png", "path:id_", "path:id_matte_4view.png",
                     "path:id_matte_legend.json", "path:individual_locks_both_sides.png", "path:iso_",
                     "path:isolated_diff_6layer.png", "path:isolated_vs_sheet2_side_by_side.png",
                     "path:map_unified_", "path:matte_", "path:plates", "path:silhouette_diff_4view.png",
                     "path:traced_rails_overlay.png", "path:turn_cel_", "path:turn_clay_",
                     "path:turn_id_", "path:turntable_8view.png"),
                    "offline stylized-hair spec QA/review outputs written under owned_paths.require_writable; never "
                    "Angelo grant or account state"),
    **dict.fromkeys((
        "hair_turnaround_cycles.TMP_PREFIX", "hair_turnaround_cycles.TMP_FRAME_FILE",
        "hair_turnaround_view.ATOMIC_TMP_PREFIX", "hair_turnaround_view.ATOMIC_TMP_SUFFIX",
        "hair_turnaround_view.SHEET_SUFFIX", "hair_turnaround_view.PNG_SUFFIX",
    ), "per-angle hair turnaround comparison PNGs and private atomic/Cycles temp files written under "
       "require_write_path(..., forbid_symlinks=True) and owned_paths.require_writable; never grant state"),
    **dict.fromkeys(("antigravity_cli.NAME", "path:agy", "path:.cache"),
                    "Google's Antigravity CLI: its program's name, and the cache folder its home has for it; never "
                    "Angelo's state"),
    "path:colour_audited.json": "a shipped asset the add-on only reads (the colour libraries' audit)",
    "path:/proc/self/fdinfo/": ("the kernel's read-only facts about this process's own open descriptors: the FBX "
                                "folder reader reads a held directory's or file's mount id there (fbx_textures) and "
                                "writes nothing"),
    _FAB_CHROME_PROBE + ":path:lockfile": ("Chrome owns this profile lock. Fab opens the existing entry relative to "
                                          "the held profile with read and DELETE access to check for a sharing "
                                          "conflict, and can delete a surviving entry during profile retirement."),
    "fab_browser_x11_relay.NO_AUTHORITY": ("a name inside the held private profile that nothing ever creates: the "
                                           "browser's XAUTHORITY, so it finds no X credential to send; no grant or "
                                           "agent path reads or names it"),
    "private_roots._FAB_TMP": ("the system-owned temp directory (macOS /private/tmp, Linux /tmp). File tools protect "
                               "the Fab-prefixed family under this parent, and Fab creates only its checked private "
                               "child."),
    **dict.fromkeys((
        "action_operator_spec.PROPERTY_NAME", "action_world.COMMITTED_NAME", "auto_reasons.WRITE_FILE",
        "change_feed.TURN_CONTEXT_NAME", "crash_report.SCHEMA", "data_read_values.LOADS_FILE",
        "derived_checks.DEFAULT_MATERIAL_NAME", "derived_checks.DEFAULT_PRIMITIVE_NAME",
        "derived_checks.DEFAULT_SHADER_NAME", "external_cli_files.RUNTIME_NAME", "external_host.KILL_SWITCH_NAME",
        # The Windows listener's pipe name prefix: a kernel pipe object, never a file (its random name is kept in the
        # endpoint record, external_cli_protocol.ENDPOINT_FILE, which is judged as who may connect).
        "cli_pipe_windows_api.PIPE_PREFIX",
        # A Windows npm CLI's own package folders, only read to judge which packages it may load (cli_windows_package):
        # npm's, never a file of Angelo's.
        "path:node_modules",
        "external_mcp.SERVER_NAME", "fab_catalog.THUMB_HOST", "fab_settings.NAME",
        "fal_queue.QUEUE_HOST", "flow_nodes.VIDEO_IDNAME", "goal_spec.TOOL_NAME", "learn_guide_spec.TOOL_NAME", "planning_spec.TOOL_NAME",
        "input_policy.RENDER_OPERATOR", "job_render_outputs.LAYERS_NAME", "managed_policy.DOMAIN",
        "render_extensions.ENGINE_PATH", "script_source.SCRIPT_FILE", "script_store.TOOL_NAME",
        "secret_service_linux.SCHEMA", "secret_service_linux.SECRETS_BUS_NAME", "studio_assets.LIBRARY_NAME",
        "shape_key_drivers.SYNC_VAR_NAME", "shape_key_drivers._PREFIX", "shape_key_presets.PRESET_SCHEMA",
        "desktop_linux.PORTAL", "desktop_linux.PORTAL_PATH",   # The desktop portal's D-Bus name and object path.
        "tension_map_logic.MODIFIER_NAME", "flesh_logic.MODIFIER_NAME", "ik_controls.IK_NAME", "ik_controls.ROT_NAME", "ik_controls.FOLLOW_NAME",
        # Decals: a modifier, data-block name prefixes, an attribute and a UV map inside the file. The baked material's
        # and images' name prefix moved from decal_bake to decal_bake_records (decal audit; decal_bake aliases it).
        "decal.DEFORM_NAME", "decal_bake_records.PREFIX", "decal_material.IMAGE_PREFIX", "decal_material.OPACITY",
        "decal_material.UV_NAME", "decal_images.RELIEF_PREFIX", "decal_images.NORMALS_PREFIX",
        "view_passes.UNSET_SPACE", "view_spec.TOOL_NAME", "web_link_assets.DISPLAY", "worker_chat_arrival.CONSENT",
        "worker_chat_arrival.STOP",
        "path:..", "download_spec.NAME", "bake_check_host.SCENE_NAME", "bake_cage_host.CAGE_NAME",
        # Scatter node groups (data-blocks in the file); scatter_nodes_2_1 keeps 2.1.0's group for rebuilding old systems.
        "scatter_nodes.GROUP_NAME", "scatter_nodes_2_1.GROUP_NAME", "scatter_wind.GROUP_NAME",
        "look_nodes.GROUP_NAME", "look_nodes.NODE_NAME",
        "look_nodes_2_1.GROUP_NAME",   # 2.1.0's look group, rebuilt for a moment to recognise a look 2.1.0 saved.
        "sky_nodes.WORLD_NAME",   # The name of the World datablock Sky and Sun makes, never a file.
        "anim_layers.BASE_NAME",   # The bottom layer's name on an Action that gains layers: a data name, no state.
        # A lens length in millimetres (a number): an orbit's distance divides by it, which the scan reads as a join.
        "external_look_args.LENS_MM",
        # Strict script protection's preference property (an add-on preference Blender saves with the person's
        # preferences, never a file of Angelo's); turning it off is guarded (grant_guard.setting_allowed).
        "strict_protection.NAME",
        # The + menu's folded composer rows' action and feature prefix ("composer_approval"): a name, never a file.
        "chat_destinations.FOLD_PREFIX",
        "pixel_art.LAYOUT_MAP",   # The UV map Pixel Art lays its texels out on: a mesh attribute's name.
        # v2.5.0 Garment Studio / Wrinkle Maps / Pattern Tools / Flat Retopo / Procedural Shell / Deformable Physics:
        # Blender modifier, Geometry Nodes group, shader frame, shape key, and text-block names; never state files.
        "deformable_solver_spec.CACHE_MOD_NAME",
        "deformable_solver_spec.TEAR_MOD_NAME",
        "deformable_solver_spec.TEAR_NG_NAME",
        "garment_flat_retopo_tools.SEAM_STATUS_TEXT_NAME",
        "garment_pattern_spec.FLAT_SK_NAME",
        "garment_procedural_spec.BODY_MASK_MOD_NAME",
        "garment_studio_spec.SUBSURF_MOD_NAME",
        "garment_studio_spec.WEIGHTED_NORMAL_MOD_NAME",
        "wrinkle_maps_spec.WRINKLE_MOD_NAME",
        "wrinkle_maps_spec.WRINKLE_NODE_GROUP_NAME",
        "wrinkle_maps_spec.WRINKLE_SHADER_FRAME_NAME",
        "volume_sdf_engine.SDF_MOD_NAME",
        "parametric_array_geonodes.ARRAY_MOD_NAME",
        "rig_transfer_studio_donor.STUDIO_DONOR_MESH_NAME",
        "rig_transfer_studio_donor.STUDIO_DONOR_RIG_NAME",
        "rig_transfer_backup.TRANSFER_ARMATURE_MOD_NAME",
        "path:_",
    ), _X_NOT_FILE),
    **dict.fromkeys((
        "fal_video.VIDEO_FILE", "hidden_copy.SUFFIX", "job_render_outputs.JPEG2000_CODESTREAM",
        "job_render_video.EXTENSION", "library_files.PLAIN_GLB", "engine_preflight.REPORT_SUFFIX",
        "studio_video.THUMBNAIL", "engine_link_assets.WORKING_FOLDER", "path:export.glb", "path:live.glb",
        "path:scene.glb", "path:render.blend", "path:out.blend", "path:converted.blend", "path:converted.json",
        "path:job.json", "path:result.json", "path:spec.json", "path:world.blend", "path:world.exr",
        "path:linear.hdr", "path:shown.bmp", "path:character.png", "path:parts.png", "path:checks", "path:packed",
        "path:part.crash.txt.partial", "path:package.json",
        "path:%d-%d.exr",   # bake_check_host: a picture of the bake check, in its scratch folder.
        "download_folders.FOLDER", "download_fetch.TEMPORARY", "path:%s (%d)%s%s",   # angelo_download's file.
        # attachment_file: a chat attachment's private copy (<state>/attachment-copies/<chat id>/, a hidden name of
        # its own), read by Angelo's own import and removed; no grant reads it and no script may open it.
        "attachment_file.FOLDER", "attachment_file.TEMPORARY",
        # A connected app's attached picture, decoded into a private temporary folder for the conversation's own
        # reference store to copy (external_agent.AgentUi.attach), then removed.
        "path:attachment-%d%s",
        # Quick Helpers' Save Version: the copy of the person's own file, saved under a reserved hidden name in the
        # file's versions folder and published by an exclusive link as "<name> vNNN.blend" (helpers_files).
        "path:.angelo-version-",
        # pixel_art_export: same-directory temporary/recovery staging file prefix (.angelo-pixel-<hex>.part) used
        # for atomic PNG/palette replacement in the person's export folder; removed on finish, never grant state.
        "path:.angelo-pixel-",
        # external_background_paths / external_background_cli: non-clobbering working copy suffix ("<stem> (Angelo copy).blend"),
        # short 0o700 blank-scene staging blend ("a.blend") and Blender's "@" atomic save suffix under the user's output folder.
        "path:).blend", "path:a.blend", "path:@",
        # v2.5.0 dynamic wrinkle map exports, pattern SVG export, takes batch output & deformable simulation point-cache directory: user outputs, never grant state.
        "path:%s.png",
        "path:wrinkle_pack.json",
        "path:angelo-sim-cache",
        "path:angelo-takes",
        "path:.svg",
        "path:viewport.png",
        "path:final.png",
        "path:_thumb.png",
        "path:preview.png",
        "path:_albedo.png",
        "path:_normal.png",
        "path:_roughness.png",
    ), _X_OUTPUT),
    **dict.fromkeys((
        "cli_client._IDENTITY_FILE", "view_looks.MATCAP", "path:angelo_change_clock.py", "path:angelo_headless.py",
        "path:angelo_app_launch.py",   # The add-on's app_launch, loaded by its path where scripts/modules is not on sys.path.
        "path:angelo_live_windows.py",   # The shared window walker, loaded by its path where scripts/modules is not on sys.path.
        "path:color_spaces.py", "path:fab_convert_child.py", "path:pdf_text_worker.py", "path:render_child.py",
        "path:studio_assets_convert.py", "path:tls_distrust.py", "path:video_encode_child.py",
        "path:view_exr_worker.py", "path:web_fetch_hook.py", "path:web_world_bake.py",
        "path:pypdf-6.21.2-py3-none-any.pyz", "path:vendor", "path:Inter.woff2", "path:welcome-banner.png",
        "path:index.html", "path:release_notes.json", "path:api_drift.json", "path:human_base_meshes",
        "path:body_female_stylized.blend", "path:body_male_stylized.blend", "path:hand_realistic.blend",
        "path:human_base_meshes.json", "path:component_packs_manifest.json", "path:base_mesh_thumbs", "path:unity_package", "path:unreal_plugin",
        "path:AngeloRender",
        "path:godot_addon", "path:update_helpers", "path:web_preview", "path:session_page", "path:modules", "path:angelo_identity.json",
        # v2.5.0 shipped bundled read-only Apache-2.0 learned optimizer weights.
        "deformable_solver_utils.DEFAULT_WEIGHTS_FILENAME",
        "path:addons_core", "path:angelo_agent", "path:native",
        "path:config.ocio", "path:release/branding/angelo/exports",
        "scatter_spec.PRESET_DIR", "path:biomes", "path:%s.angelo-biome.json",   # The shipped biome presets.
        "face_webcam_mocap.FACECAM_HELPER",
    ), _X_SHIPPED),
    **dict.fromkeys((
        "path:.bun", "path:.cargo", "path:.local", "path:/Applications", "path:/proc/self/mountinfo", "path:/tmp",
        "path:/usr/bin/sandbox-exec", "path:AppData", "path:Application Support", "path:ChatGPT",
        "path:CloudStorage", "path:Contents/Info.plist", "path:Contents/MacOS",
        "path:Google/Chrome/Application/chrome.exe", "path:Library", "path:Links", "path:MacOS", "path:Microsoft",
        "path:Mobile Documents", "path:Programs", "path:ProjectSettings", "path:ProjectVersion.txt", "path:Roaming",
        "path:SingletonLock", "path:SingletonCookie", "path:SingletonSocket",   # Chrome's; Fab only reads the links.
        "path:System32", "path:Volta", "path:WinGet", "path:WindowsApps",
        "path:WindowsPowerShell", "path:apps", "path:bash.exe", "path:bin", "path:bus", "path:chocolatey",
        "path:cmd.exe", "path:current", "path:fnm", "path:git", "path:node-versions", "path:node.exe",
        "path:nodejs", "path:npm", "path:pnpm", "path:powershell.exe", "path:scoop", "path:shims", "path:stat",
        "path:v1.0",
        "path:/etc/resolv.conf",   # download_names reads this machine's DNS search domains.
        "path:comm",   # engine_detect reads /proc/<pid>/comm: a process's name, the kernel's.
        "path:log",   # runtime_launch: Codex's log folder for Angelo threads (codex-state), written by Codex only.
        "runtime_environment.SYSTEM_PATH",   # The system's own program folders, the PATH of Angelo's Linux runtime.
        "path:/proc", "path:/proc/%d/%s",   # fab_browser_linux reads the kernel's process facts (stat, exe, args).
        # fab_browser_x11_relay_io._connector: the kernel's record of Angelo's own pidfd (the Pid: line), read only.
        "path:/proc/self/fdinfo/%d",
        "path:.Xauthority",   # fab_browser_x11 reads the session's X cookie, as libX11 does; never writes it.
        "fab_browser_process.MACOS_CHROME",   # Google Chrome's own program on macOS: checked and started, never written.
        "fab_browser_signature.MACOS_CHROMIUM",   # Chromium's own program on macOS: recorded at startup, hashed, started.
        # Where Windows installers put Claude Desktop, Cursor and VS Code: external_setup only asks whether they exist.
        "path:AnthropicClaude", "path:cursor", "path:Microsoft VS Code",
        "path:cmd",   # Git for Windows' program folder (<Git>\cmd\git.exe), searched as PATH is: cli_windows.find_git.
        "path:node_scope.cjs",   # Angelo's own preload, shipped in its install, read by Node: cli_windows._scoped.
    ), _X_OTHER),
    **dict.fromkeys((
        "blender_asset_index.PREFIX",
        "card_host_input.PREFIX",
        "claude_stream.HOST_TOOL_PREFIX",
        "context_ledger.WORKSPACE_PREFIX",
        "conversations_popover.PREFIX",
        "data_read_values.PATH",
        "endpoint_connections.MODE_PREFIX",
        "endpoint_connections.PERSONAL_PREFIX",
        "gateway_capabilities.PATH",
        "godot_link_assets.NAME_PREFIX",
        "legacy_names.LEGACY_TOOL_PREFIX",
        "legacy_names.TOOL_PREFIX",
        "action_kind_suggest.TOOL_PREFIX",   # Angelo's tool-name prefix, set aside when matching a kind.
        "library_spec.PREFIX",
        "memory_context.RESULT_PREFIX",
        "product_env.PREFIX",
        "schema_compaction._REFERENCE_PREFIX",
        "stage_names.PREFIX",
        "stage_time_map.PREFIX",
        "hand_grab_displayed.PREFIX",
        "team_library_spec.PREFIX",
        "team_signin.CALLBACK_PATH",
        "worker_spec.PREFIX",
        "web_link_assets.NAME_PREFIX",
        "blender_release.RELEASE",
        "cli_client.BLENDER_SERIES",
        "update_install.MAC_TOOL_PATH", "update_install.LINUX_TOOL_PATH",
        "worker_channel.PIPE_PREFIX",
        "bake_maps_graph.PREFIX",
        "cache_affinity.PREFIX",
        "job_render_outputs.MAIN_PREFIX",
        "project_folder_store.LEDGER_PREFIX",
        "path:-",
        "path:.",
        "path:/",
    ), _X_NOT_FILE),
    **dict.fromkeys((
        "path:.blend",
        "path:.fbx",
        "path:.glb",
        "path:.img",
        "path:.json",
        "path:.lock",
        "path:.mp4",
        "path:.part",
        "path:.part.json",
        "path:.png",
        "path:.pc2",
        "path:.py",
        "path:.tmp",
        "path:.cmd",
        "path:.tmp.glb",
    ), _X_SUFFIX),
    **dict.fromkeys((
        "base_mesh_thumbs.FOLDER",
        "connect_hero.ASSETS",
        "human_base_meshes.FOLDER",
        "human_base_meshes.RELATIVE",
        "ref_sandbox_assets._MESH_DIR",
        "pdf_text.VENDOR",
        "preview_branding._exports",
        "script_api_table.TABLE_PATH",
        "web_preview_server.PAGE_ROOT",
        "session_page_site.PAGE_ROOT",
        "update_install.HELPER_FOLDER",
        "path:fonts/DejaVuSansMono.woff2",
    ), _X_SHIPPED),
    **dict.fromkeys((
        "blender_folders.FOLDER_MAC",
        "blender_folders.FOLDER_UNIX",
        # Blender's own install/resource/portable dirs and companion programs read by blender_folders and
        # script_confinement_blender for startup protection; never Angelo state.
        "path:Resources", "path:portable", "path:blender", "path:blender.exe", "path:blender.shared",
        "desktop_os.CORE_FOUNDATION_PATH",
        "desktop_os.IOKIT_PATH",
        "keychain_macos.CORE_FOUNDATION_PATH",
        "keychain_macos.SECURITY_PATH",
        "secret_service_linux.FLATPAK_INFO",
        "update_stage_mac.TASKPOLICY",
        "path:/proc/%d/status",
        "path:exe",
        # update_card.linux_recovery: "<name> <n>" when a kept folder or note name beside the install is taken.
        "path:%s %d%s",
        "path:/proc/meminfo",
        # process_identity: Linux's own process facts (a start time, a parent, an owner), read only.
        "path:/proc/%d/stat", "path:/proc/stat", "process_identity.PROC_STATUS",
        # external_build.bundle_version: another Angelo build's own bundle Info.plist, read to name that build.
        "path:Contents", "path:Info.plist",
        # addon_compat_live._manifest: an installed extension's own manifest, read only to judge it against an update.
        "path:blender_manifest.toml",
        "path:/Script/Engine",
        "path:colormanagement",
        "path:fonts",
        "path:installation/bin",
    ), _X_OTHER),
    # script_confinement_blender.pycache_mirrors: asks importlib's cache_from_source where a folder's bytecode goes.
    "path:mirror.py": _X_PATH_RULE,
    # Where the Fab browser keeps its cache and crash dumps, inside its private profile: Angelo names them to Chrome.
    "path:Cache": _X_PATH_RULE, "path:Crash Reports": _X_PATH_RULE,
    **dict.fromkeys(("path:LaunchAgents", "path:Start Menu", "path:Startup", "path:Windows", "path:autostart",
                     "path:systemd", "path:user", "path:PowerShell", "path:WindowsPowerShell",
                     "path:Documents"), _X_OS_STARTUP),
    # script_confinement_startup.linux_session_startup: systemd environment.d, D-Bus session services, default
    # applications (mimeapps.list, a desktop's <name>-mimeapps.list) and KDE Plasma's env/shutdown scripts.
    **dict.fromkeys(("path:environment.d", "path:dbus-1", "path:services", "path:mimeapps.list",
                     "path:%s-mimeapps.list", "path:plasma-workspace", "path:env", "path:shutdown"), _X_OS_STARTUP),
    # `Preferences`: macOS's ~/Library/Preferences, named only as the folder of OpenAL Soft's alsoft.conf there.
    **dict.fromkeys(("path:Preferences", "path:alsoft.conf", "path:alsoft.ini", "path:alsa", "path:pulse",
                     "path:pipewire"), _X_AUDIO_CONFIG),
    # 2.1.0 agent UX (v210-agent-ux): a message, a data-block name, a sheet's action prefix, a picture suffix.
    **dict.fromkeys(("context_folder.NO_FOLDER", "project_rules_host.TEXT_NAME", "rules_sheet.PREFIX"), _X_NOT_FILE),
    # 2.2.0: what a script refused at an attachment's private copy reads (messages, never a file Angelo opens).
    **dict.fromkeys(("attachment_refusal.FILE", "attachment_refusal.FOLDER"), _X_NOT_FILE),
    # Several folders (2.1.0): the tools' messages to the model.
    **dict.fromkeys(("context_folder.NAME_FOLDER", "context_folder.UNKNOWN_FOLDER", "context_folder_write.MISSING_FILE",
                     "auto_reasons.CONFIG_FILE"), _X_NOT_FILE),   # The last: an Auto reason's code.
    "path:.jpg": _X_SUFFIX,
    "path:nvidia-smi.exe": ("NVIDIA's own program in the Windows folder or the driver's (motion_capability), run to "
                            "read the GPUs: the system's, never a file Angelo writes"),
    # Unreal 5.9 render engine (doc/angelo/unreal_render.rst): actor tag prefixes, in-editor virtual package path,
    # stdio JSON-RPC line prefix, shipped MIT bridge helper, and separately built/installed Unreal 5.9 executables.
    **dict.fromkeys((
        "unreal_plugin/AngeloRender/angelo_render_bridge.TAG_LIGHT_PREFIX",
        "unreal_plugin/AngeloRender/angelo_render_bridge.TAG_OBJ_PREFIX",
        "unreal_plugin/AngeloRender/angelo_render_bridge.TEMP_PACKAGE_PATH",
        "unreal_render_math.RPC_PREFIX",
    ), _X_NOT_FILE),
    "path:angelo_render_bridge.py": ("MIT Unreal-side bridge helper shipped read-only under unreal_plugin/AngeloRender "
                                     "and copied into the temporary ang_ue_ scratch host workspace; never grant state"),
    **dict.fromkeys((
        "path:Engine/Binaries/Linux",
        "path:Engine/Binaries/Mac",
        "path:Engine/Binaries/Win64",
        "path:AgentEditor",
        "path:AgentEditor.app/Contents/MacOS/AgentEditor",
        "path:AgentEditor.exe",
        "path:UnrealEditor",
        "path:UnrealEditor-Cmd.exe",
        "path:UnrealEditor.app/Contents/MacOS/UnrealEditor",
        "path:UnrealEditor.exe",
    ), _X_OTHER),
}


# ---- Operators: what the source declares, in Python and in C (the in-app suite checks the live registry) ----------

# Operators made at run time, which no class statement shows: "module.function" that makes them -> the idnames it makes.
# The in-app suite checks each against the live registry; a type() call with a bl_idname anywhere else fails the scan.
DYNAMIC = {"script_errors.grouped": ("angelo.apply_approved_script",)}
# Operators guarded through another's entry in grant_guard.REGISTRY rather than run by AuditTests (grouped siblings).
GROUPED = {"angelo.apply_approved_script": ("applies an approved script as approve does, as one grouped Undo step; "
                                            "guarded as its parent (grant_guard.REGISTRY copies its entry)")}

# Operators registered only under a condition: idname -> (module of the add-on, its function that says whether they
# are registered, why). The in-app suite asks the function: registered exactly when it answers True, never otherwise.
REGISTERED_WHEN = {
    "angelo.session_rail_input": ("parallel_access", "enabled",
                                  "the session rail exists only where parallel edit does (session_rail_input.register)"),
    "angelo.about": ("preview_branding", "installed",
                     "the stock-Blender preview's dialog: only its launchers install it (scripts/angelo/launch*.py)"),
    "angelo.welcome": ("preview_branding", "installed", "as angelo.about"),
}

_OPERATOR_BASE = re.compile(r"(^|\.)Operator$|_OT_")
_BLENDER_TOOL_TYPES = frozenset({"bpy.types.WorkSpaceTool", "bpy_types.WorkSpaceTool"})
_OPERATOR_METHODS = frozenset({"execute", "invoke", "modal"})
_COMPOUND_STMTS = tuple(
    cls for name in ("If", "For", "AsyncFor", "While", "With", "AsyncWith", "Try", "TryStar", "Match")
    if (cls := getattr(ast, name, None)) is not None
)
_OPERATOR_ID = re.compile(r"^[a-z][a-z0-9_]*\.[a-z0-9_]+$")   # "module.name": menus and panels are "ANGELO_MT_x".
_C_OPERATOR = re.compile(r"ot->idname\s*=\s*\"([A-Z][A-Z0-9]*_OT_[a-z0-9_]+)\"")
# ``ot->idname = NAME;`` with ``NAME = "X_OT_y"`` a constant of the same file (asset_angelo_media.cc's DROP_OP).
_C_OPERATOR_NAMED = re.compile(r"ot->idname\s*=\s*([A-Za-z_][A-Za-z0-9_]*)\s*;")
_C_CONSTANT = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\"([A-Z][A-Z0-9]*_OT_[a-z0-9_]+)\"")


def python_idname(c_idname):
    """``ASSET_OT_angelo_drag`` -> ``asset.angelo_drag``, as ``bpy.ops`` names it."""
    module, _ot, name = c_idname.partition("_OT_")
    return "%s.%s" % (module.lower(), name)


def sources():
    """(key, tree) of every Python file in the add-on, subpackages included: a top-level module's key is its name, a
    nested file's its path below the add-on without ``.py``. Parsed once per run; no scanner changes a tree."""
    return iter(_parsed())


@functools.lru_cache(maxsize=1)
def _parsed():
    out = []
    for path in sorted(ADDON.rglob("*.py")):
        relative = path.relative_to(ADDON).with_suffix("")
        out.append(((relative.name if len(relative.parts) == 1 else relative.as_posix()),
                    ast.parse(path.read_text(encoding="utf-8"))))
    return tuple(out)


def _text(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _class_idname(node):
    for item in node.body:   # ``bl_idname = "x.y"`` or ``bl_idname: str = "x.y"``.
        target = item.targets[0] if isinstance(item, ast.Assign) else item.target if isinstance(item, ast.AnnAssign) \
            else None
        if getattr(target, "id", "") == "bl_idname":
            return _text(item.value) or "(not a literal: %s)" % ast.unparse(item.value)
    return None


def _maker(tree, call):
    """"function" (or "Class.method") whose body holds ``call``, or "<module>"."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(sub is call for sub in ast.walk(node)):
            return node.name
    return "<module>"


def _dotted_parts(node):
    """Return ``('a', 'b', 'c')`` for ``a.b.c``, or ``None`` for non-dotted base expressions."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return tuple(reversed(parts))
    return None


def _child_statements(stmt):
    for attr in ("body", "orelse", "finalbody"):
        block = getattr(stmt, attr, None)
        if block:
            yield from block
    for handler in getattr(stmt, "handlers", ()):
        yield from handler.body
    for case in getattr(stmt, "cases", ()):
        yield from case.body


def _add_import(imports, local, target):
    bucket = imports.setdefault(local, [])
    if target not in bucket:
        bucket.append(target)


def _add_alias(aliases, name, target):
    bucket = aliases.setdefault(name, [])
    if target not in bucket:
        bucket.append(target)


def _record_target_alias(target, value, aliases):
    """Record a static module-level assignment ``name = dotted.expr`` (or ``None`` when non-dotted/dynamic)."""
    if isinstance(target, ast.Name):
        _add_alias(aliases, target.id, _dotted_parts(value))
    elif isinstance(target, (ast.Tuple, ast.List)):
        if isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts):
            for sub_target, sub_value in zip(target.elts, value.elts):
                _record_target_alias(sub_target, sub_value, aliases)
        else:
            for sub in ast.walk(target):
                if isinstance(sub, ast.Name):
                    _add_alias(aliases, sub.id, None)


def _record_import(node, module_key, imports):
    """Record explicit add-on imports and external/Blender aliases bound by ``node`` in ``module_key``."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            parts = tuple(alias.name.split("."))
            if alias.asname:
                target = ("addon_path", parts[1:]) if parts[0] == "angelo_agent" else ("ext", parts)
                _add_import(imports, alias.asname, target)
            else:
                target = ("addon_path", ()) if parts[0] == "angelo_agent" else ("ext", (parts[0],))
                _add_import(imports, parts[0], target)
    elif isinstance(node, ast.ImportFrom):
        if node.level >= 1:
            pkg_parts = tuple(module_key.split("/")[:-1])
            if node.level - 1 > len(pkg_parts):
                return
            base_parts = pkg_parts[:len(pkg_parts) - (node.level - 1)]
            mod_parts = base_parts + (tuple(node.module.split(".")) if node.module else ())
            for alias in node.names:
                if alias.name == "*":
                    continue
                _add_import(imports, alias.asname or alias.name, ("addon_path", mod_parts + (alias.name,)))
        else:
            mod_parts = tuple(node.module.split(".")) if node.module else ()
            is_addon = bool(mod_parts) and mod_parts[0] == "angelo_agent"
            for alias in node.names:
                if alias.name == "*":
                    continue
                target = ("addon_path", mod_parts[1:] + (alias.name,)) if is_addon \
                    else ("ext", mod_parts + (alias.name,))
                _add_import(imports, alias.asname or alias.name, target)


class _Scope:
    """Lexical binding table for classes, explicit imports, and module-level static aliases."""

    __slots__ = ("module", "parent", "classes", "imports", "aliases")

    def __init__(self, module, parent=None):
        self.module = module
        self.parent = parent
        self.classes = {}
        self.imports = {}
        self.aliases = {}


class _OperatorClassifier:
    """Shared classifier for ``source_operators`` and ``_Resolver.operators``. Resolves intra- and cross-module
    class inheritance across ``trees`` via explicit add-on imports, Blender type aliases, and unambiguous
    module-level static aliases without reading from disk. Pure ``bpy.types.WorkSpaceTool`` toolbar entries (no
    ``Operator`` base and no ``execute``/``invoke``/``modal`` on the class or any ancestor) are excluded because
    they register through ``bpy.utils.register_tool``, never ``bpy.ops``."""

    def __init__(self, trees):
        self.trees = trees
        self.module_scopes = {}
        self.module_classes = {}
        self.class_scopes = {}
        self.class_body_scopes = {}
        self._class_cache = {}
        for module, tree in trees.items():
            scope = _Scope(module)
            self.module_scopes[module] = scope
            class_defs = []
            self.module_classes[module] = class_defs
            self._populate(tree.body, scope, scope, class_defs)

    def _populate(self, statements, scope, fn_parent, class_defs):
        is_module_scope = scope.parent is None
        for stmt in statements:
            if isinstance(stmt, ast.ClassDef):
                scope.classes.setdefault(stmt.name, []).append(stmt)
                self.class_scopes[id(stmt)] = scope
                class_defs.append(stmt)
                body_scope = _Scope(scope.module, scope)
                self.class_body_scopes[id(stmt)] = body_scope
                self._populate(stmt.body, body_scope, fn_parent, class_defs)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn_scope = _Scope(scope.module, fn_parent)
                self._populate(stmt.body, fn_scope, fn_scope, class_defs)
            elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                _record_import(stmt, scope.module, scope.imports)
            elif is_module_scope and isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    _record_target_alias(target, stmt.value, scope.aliases)
            elif is_module_scope and isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                _record_target_alias(stmt.target, stmt.value, scope.aliases)
            elif is_module_scope and isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                _add_alias(scope.aliases, stmt.target.id, None)
            elif isinstance(stmt, _COMPOUND_STMTS):
                self._populate(_child_statements(stmt), scope, fn_parent, class_defs)

    def _match_module(self, prefix):
        if not prefix:
            return "__init__" if "__init__" in self.module_scopes else None
        key = "/".join(prefix)
        if key in self.module_scopes:
            return key
        init_key = key + "/__init__"
        if init_key in self.module_scopes:
            return init_key
        return None

    def _resolve_nested(self, cls_def, attr_names):
        current = [cls_def]
        for attr in attr_names:
            current = [
                nested for owner in current
                for nested in self.class_body_scopes[id(owner)].classes.get(attr, ())
            ]
            if not current:
                return []
        return [("class", nested) for nested in current]

    def _resolve_addon_path(self, full_path, seen_refs):
        key = ("addon", full_path)
        if key in seen_refs:
            return [("cycle", ".".join(("angelo_agent",) + full_path))]
        seen_refs = seen_refs | {key}
        if not full_path:
            return [("missing", "angelo_agent")]
        for i in range(len(full_path) - 1, -1, -1):
            mod_key = self._match_module(full_path[:i])
            if mod_key is not None:
                tail = full_path[i:]
                mod_scope = self.module_scopes[mod_key]
                head = tail[0]
                if head not in mod_scope.classes and head not in mod_scope.imports and head not in mod_scope.aliases:
                    return [("missing", ".".join(("angelo_agent",) + full_path))]
                return self._resolve_parts(mod_scope, tail, seen_refs)
        return [("missing", ".".join(("angelo_agent",) + full_path))]

    def _resolve_parts(self, scope, parts, seen_refs):
        key = ("scope", id(scope), parts)
        if key in seen_refs:
            return [("cycle", ".".join(parts))]
        seen_refs = seen_refs | {key}
        head, tail = parts[0], parts[1:]
        cur = scope
        while cur is not None and head not in cur.classes and head not in cur.imports and head not in cur.aliases:
            cur = cur.parent
        if cur is None:
            return [("unbound", ".".join(parts))]
        out = []
        for cls_def in cur.classes.get(head, ()):
            if not tail:
                out.append(("class", cls_def))
            else:
                nested = self._resolve_nested(cls_def, tail)
                out.extend(nested if nested else [("missing", ".".join(parts))])
        for kind, target_parts in cur.imports.get(head, ()):
            if kind == "ext":
                out.append(("ext", ".".join(target_parts + tail)))
            elif kind == "addon_path":
                out.extend(self._resolve_addon_path(target_parts + tail, seen_refs))
        for alias_parts in cur.aliases.get(head, ()):
            if alias_parts is None:
                out.append(("ambiguous", ".".join(parts)))
            else:
                alias_key = ("alias", id(cur), head)
                if alias_key in seen_refs:
                    out.append(("cycle", ".".join(parts)))
                else:
                    out.extend(self._resolve_parts(cur, alias_parts + tail, seen_refs | {alias_key}))
        return out

    def _resolve_base(self, scope, base_expr):
        parts = _dotted_parts(base_expr)
        if parts is None:
            return [("unbound", ast.unparse(base_expr))]
        return self._resolve_parts(scope, parts, frozenset())

    def _classify_target(self, target, visiting):
        kind, value = target
        if kind == "class":
            reaches_tool, inherits_op, has_method, hit_cycle = self._classify_class(value, visiting)
            if _OPERATOR_BASE.search(value.name):
                inherits_op = True
            return reaches_tool, inherits_op, has_method, hit_cycle
        if kind == "ext":
            return value in _BLENDER_TOOL_TYPES, bool(_OPERATOR_BASE.search(value)), False, False
        if kind == "missing":
            return False, bool(_OPERATOR_BASE.search(value)), False, False
        if kind == "cycle":
            return False, bool(_OPERATOR_BASE.search(value)), False, True
        if kind == "ambiguous":
            return False, False, False, False
        return (value in _BLENDER_TOOL_TYPES or value == "WorkSpaceTool",
                bool(_OPERATOR_BASE.search(value)), False, False)

    def _classify_class(self, node, visiting):
        node_id = id(node)
        cached = self._class_cache.get(node_id)
        if cached is not None:
            return cached
        if node_id in visiting:
            return False, False, False, True
        visiting = visiting | {node_id}
        scope = self.class_scopes[node_id]
        reaches_tool = False
        inherits_op = False
        has_method = any(
            isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name in _OPERATOR_METHODS
            for item in node.body
        )
        hit_cycle = False
        for base in node.bases:
            if _OPERATOR_BASE.search(ast.unparse(base)):
                inherits_op = True
            targets = self._resolve_base(scope, base)
            base_reaches_tool = bool(targets)
            for target in targets:
                t_tool, t_op, t_method, t_cycle = self._classify_target(target, visiting)
                if not t_tool:
                    base_reaches_tool = False
                inherits_op = inherits_op or t_op
                has_method = has_method or t_method
                hit_cycle = hit_cycle or t_cycle
            if base_reaches_tool:
                reaches_tool = True
        result = (reaches_tool, inherits_op, has_method, hit_cycle)
        if not hit_cycle:
            self._class_cache[node_id] = result
        return result

    def is_operator_class(self, node):
        """True when ``node`` declares an operator class (by Operator ancestry or ``module.name`` ``bl_idname``,
        excluding pure ``WorkSpaceTool`` toolbar entries)."""
        reaches_tool, inherits_op, has_method, _ = self._classify_class(node, frozenset())
        if inherits_op:
            return True
        idname = _class_idname(node)
        if not _OPERATOR_ID.match(idname or ""):
            return False
        return not (reaches_tool and not has_method)


def source_operators():
    """{bl_idname: ["module.Class", ...]} of every operator the add-on's source declares: classes anywhere in a file
    (nested in functions and branches too), subclasses of Angelo operators, annotated bl_idnames, and literal
    ``type(...)`` classes; and the makers of non-literal ``type()`` operators, "module.function" -> idnames, which must
    be in DYNAMIC. Two classes with one idname stay two entries."""
    found, makers = {}, {}
    trees = dict(sources())
    classifier = _OperatorClassifier(trees)
    for key, tree in trees.items():
        for node in classifier.module_classes[key]:
            if classifier.is_operator_class(node):
                idname = _class_idname(node)
                found.setdefault(idname or "(no bl_idname) %s.%s" % (key, node.name), []).append(
                    "%s.%s" % (key, node.name))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "type" and len(node.args) == 3 \
                    and isinstance(node.args[2], ast.Dict):
                for name, value in zip(node.args[2].keys, node.args[2].values):
                    if _text(name) == "bl_idname":
                        literal = _text(value)
                        if literal:
                            found.setdefault(literal, []).append("%s.type()" % key)
                        else:
                            makers.setdefault("%s.%s" % (key, _maker(tree, node)), []).append(ast.unparse(value))
    return found, makers


def c_operators():
    """{bpy idname: "file"} of every operator Blender's C/C++ registers whose idname names Angelo, or None in a checkout
    without the C sources (a sparse worktree; the in-app suite still sees them live)."""
    if not SOURCE.is_dir():
        return None
    found = {}
    for path in sorted(SOURCE.rglob("*")):
        if path.suffix in (".c", ".cc", ".cpp", ".h", ".hh"):
            text = path.read_text(encoding="utf-8", errors="replace")
            constants = dict(_C_CONSTANT.findall(text))
            idnames = [match.group(1) for match in _C_OPERATOR.finditer(text)]
            idnames += [constants.get(match.group(1), "") for match in _C_OPERATOR_NAMED.finditer(text)]
            for c_idname in idnames:
                if "angelo" in c_idname.lower():
                    found[python_idname(c_idname)] = path.relative_to(ROOT).as_posix()
    return found


# NOT_A_GRANT operators that do reach grant code (``grant_reach``), each with why that does not make it a grant.
# Anything else reaching grant code fails InventoryTests: it is a grant (AUDIT) or a misreading to fix.
REACHES_GRANT_CODE = {
    "angelo.model_picker": ("prepare_controller binds the chat to the connection and options the person already chose "
                            "(choosing them is AUDIT's select_model, connection_use and use_connection); as an entry it "
                            "refuses inside agent code"),
    "angelo.refresh_models": "as model_picker: prepare_controller applies choices already made, and refuses inside agent code",
    "angelo.library_input": ("routes the person's press on the Library's Fab Connect, a C region of the overlay, to "
                             "fab_ui's connection request in that press's ticket scope; library_host.fab_connect and "
                             "fab_reconnect (Sign in to Fab) start a connection only in a C grant scope and are entries, "
                             "so a search, a script or a timer starts none (v201-local-models, 2026-11-15)"),
    "angelo.narrow": ("only narrows, whichever choice: Ask or Read only, Fast off, voice stopped, the engine link off, "
                      "this chat's script trust off, Always allow scripts off; each effect is run and judged narrowing "
                      "by test_native_grant_operators (test_every_choice_only_narrows)"),
    "angelo.auto_rig": ("rig_auto.build is an entry only so that agent code can't rig past the person's review (the "
                        "break-it of 187375ca829, M2); it grants nothing: the person's run builds a rig in their scene, "
                        "and the invoke opens the markers, refusing agent code first"),
    "angelo.auto_rig_markers": ("as auto_rig: the person's Enter in the marker modal builds through the rig_auto.build "
                                "entry, which refuses inside agent code and an agent-started modal; it grants nothing"),
    "angelo.external_app_disconnect": ("external_setup.disconnect is an entry only so that agent code can't call it "
                                       "(ACCOUNT_OPERATORS, refused to scripts); at the person's click it takes "
                                       "Angelo out of the outside app's settings: narrows, no grant"),
    "angelo.connection_remove": ("mcp_sessions.forget and mcp_store.delete_bundle_async are entries only so that agent "
                                 "code can't clear a person's MCP OAuth session (ACCOUNT_OPERATORS, refused to "
                                 "scripts); at the person's click removing a connection narrows, no grant"),
}


# NOT_A_GRANT operators that write grant state (``grant_state_reach``; break-it S1), each with why that is no grant:
# it narrows, or puts back exactly what the person had granted. Anything else writing grant state fails.
WRITES_GRANT_STATE = {
    "angelo.markup_viewer": ("the person's own Send in the picture viewer sends the chat's message as the composer does "
                             "(console.send_message): the chat saves with its messages; its options never change"),
    "angelo.chat_input": ("routes the person's real keys and clicks in the chat: a sent message saves the chat with its "
                          "messages (and binds a worker's chat to its part file); the chat's options change only "
                          "through set_options, an entry, in the press's C ticket"),
    "angelo.delete_conversation": ("moves a chat, its saved options with it, to Recently Deleted, where they grant "
                                   "nothing: narrows"),
    "angelo.restore_conversation": ("brings a deleted chat back with exactly the options the person had given it: their "
                                    "own earlier grant, never a wider one"),
    "angelo.external_app_disconnect": ("takes Angelo out of the outside app's settings and puts back the app's own backup "
                                       "of them: narrows"),
    "angelo.team_sign_out": "ends the team sign-in, and with it the cache-affinity secret it held: narrows",
    "angelo.narrow": ("turning Always allow scripts off writes its revocation marker: narrows (each choice is run and "
                      "judged by test_every_choice_only_narrows)"),
}

# Every tool the agent may call only after the person's approval card (tool_specs: not read-only) -> the operators
# that do the same thing at the person's own click, and why the card does not apply to them (break-it S3). A twin is
# in AUDIT, or in NOT_A_GRANT with a reason of its own. A new card-gated tool fails until it is mapped here.
_NO_TWIN = "no operator does this at a click: only the agent's call, after its card"
APPROVAL_TWINS = {
    "angelo_accept_preview": (("angelo.accept_native_preview",), "the person's Accept is itself a grant: AUDIT"),
    "angelo_discard_preview": (("angelo.discard_native_preview",), "discarding narrows: the card only says what is lost"),
    "angelo_app_feature": (("angelo.godot_link_install", "angelo.godot_link", "angelo.markup_picture"),
                           "the + menu row's own grants: AUDIT; MARKUP opens the picture viewer (NOT_A_GRANT)"),
    "angelo_engine_link": (("angelo.godot_link",), "turning the link on is a grant: AUDIT"),
    "angelo_flow_run": (("angelo.flow_run",), "a paid run: AUDIT"),
    "angelo_studio_generate": (("angelo.studio_generate",), "a paid generation: AUDIT"),
    "angelo_studio_enhance": (("angelo.studio_enhance",), "a paid enhancement: AUDIT"),
    "angelo_flow_build": (("angelo.flow_create", "angelo.flow_new"),
                          "the person's own new flow: an undoable edit of their document"),
    "angelo_flow_choose": (("angelo.flow_choose",), "the person's own choice of a step's output"),
    "angelo_library_import": (("angelo.library_add",), "the person's own pick from the Library"),
    "angelo_team_library_import": (("angelo.library_add",), "the person's own pick from their team's Library"),
    "angelo_memory_update": (("angelo.project_brief",), "the person's own edit of the brief, in its dialog"),
    "angelo_set_workspace_mode": (("angelo.workspace_mode", "angelo.director_toggle", "angelo.director_toggle_viewport"),
                                  "the person's own switch of the layout"),
    "angelo_studio_create_folder": (("angelo.studio_folder",), "the person's own new folder"),
    "angelo_studio_export": (("angelo.studio_export",), "a copy to a path the person chose in a file browser"),
    "angelo_studio_import_3d": (("angelo.studio_import_3d",), "the person's own import, after its confirmation"),
    "angelo_studio_import_image": (("angelo.studio_files",), "files the person chose in a file browser"),
    "angelo_studio_move_asset": (("angelo.studio_asset",), "the person's own move, in its dialog"),
    "angelo_studio_stop": (("angelo.studio_asset_action",), "stopping narrows"),
    "angelo_engine_export": (("angelo.engine_export",), "the person chooses the engine and local file in the export browser"),
    "angelo_web_export": (("angelo.web_export",), "a file the person chose"),
    "angelo_download": ((), _NO_TWIN),   # Its card, in Ask and in Auto (download_approvals).
    "angelo_web_preview": (("angelo.web_preview",), "the person's own preview, on loopback"),
    "angelo_sculpt_program": (("sculpt.angelo_sculpt_program",), "the person's own sculpt passes: one undoable step"),
    "angelo_sculpt_batch": (("sculpt.angelo_sculpt_program",), "as angelo_sculpt_program"),
    "angelo_sculpt_region": (("sculpt.angelo_sculpt_pass",), "the person's own sculpt pass: one undoable step"),
    "angelo_sculpt_resolution": ((), _NO_TWIN),
    "angelo_prepare_sculpt": ((), _NO_TWIN),
    "angelo_apply_batch": ((), _NO_TWIN),
    "angelo_apply_recipe": ((), _NO_TWIN),
    "angelo_scene_program": ((), _NO_TWIN),
    "angelo_create_cube": ((), _NO_TWIN),
    "angelo_set_transform": ((), _NO_TWIN),
    "angelo_execute_python": ((), "applying an approved script is Approve's and its grouped sibling's: AUDIT, GROUPED"),
    "angelo_write_file": ((), _NO_TWIN),
    "angelo_delete_file": ((), _NO_TWIN),
    "angelo_context_folder_write": ((), _NO_TWIN),   # The working folder's text file: only the agent's call.
    "angelo_attachment_file": ((), _NO_TWIN),   # This chat's attachment brought into the scene: only the agent's call.
    "angelo_engine_fix": ((), _NO_TWIN),
    "angelo_job_start": ((), _NO_TWIN),
    "angelo_team_library_save": ((), _NO_TWIN),
}


def carded_tools():
    """The agent's tools that are not read-only (``tool_specs.TOOL_MAP``): each waits for the person's approval card
    unless their own standing consent covers it."""
    import importlib
    import sys
    if str(ADDON.parent) not in sys.path:
        sys.path.insert(0, str(ADDON.parent))
    specs = importlib.import_module("angelo_agent.tool_specs")
    return {name for name, spec in specs.TOOL_MAP.items() if not spec["annotations"]["readOnlyHint"]}


# ---- What an operator reaches: grant code inside a NOT_A_GRANT operator is a misclassification (break-it M1) -------

# Grant code: the ledger's writes and Angelo's own decisions (grant_authority), Angelo's automatic scope (grant_guard),
# a chat's options, and every function wrapped by grant_guard.entry.
_LEDGER = {"grant_authority": {"record", "approve_script", "automatic", "mirror"}, "grant_guard": {"automatic"}}
_ALWAYS = {"set_options"}


def _aliases(tree, module):
    """Names in ``tree`` that stand for add-on modules (``from . import x as y``, ``import angelo_agent.x``) and names
    imported from them (``from .x import f``): {local: module} and {local: (module, name)}."""
    modules, names = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("angelo_agent."):
                    modules[alias.asname or alias.name] = alias.name.removeprefix("angelo_agent.")
        elif isinstance(node, ast.ImportFrom) and node.level >= 1:
            for alias in node.names:
                if node.module:
                    names[alias.asname or alias.name] = (node.module.split(".")[-1], alias.name)
                else:
                    modules[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("angelo_agent"):
            for alias in node.names:
                if node.module == "angelo_agent":
                    modules[alias.asname or alias.name] = alias.name
                else:
                    names[alias.asname or alias.name] = (node.module.split(".")[-1], alias.name)
    return modules, names


def entries():
    """{(module, function)} of every function the add-on wraps with ``grant_guard.entry`` (``f = x.entry(f)``,
    ``Class.method = x.entry(Class.method)``): what an audited operator does, which a script could call without it."""
    found = set()
    for key, tree in sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                    and ast.unparse(node.value.func).endswith("guard.entry") and node.value.args:
                target = node.value.args[0]
                found.add((key, target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")))
    return found


def _functions(tree):
    """{name: [FunctionDef]} of every function and method in ``tree``."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.setdefault(node.name, []).append(node)
    return out


def _grant_calls(body_nodes, modules, names, entry_names, unique_methods):
    """The grant code the statements in ``body_nodes`` call directly, as "module.function"."""
    hits = set()
    for top in body_nodes:
        for node in ast.walk(top):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute):
                owner = modules.get(getattr(func.value, "id", ""), getattr(func.value, "id", ""))
                if func.attr in _LEDGER.get(owner, ()) or (owner, func.attr) in entry_names:
                    hits.add("%s.%s" % (owner, func.attr))
                elif func.attr in _ALWAYS or func.attr in unique_methods:
                    hits.add("%s.%s" % (unique_methods.get(func.attr, "?"), func.attr))
            elif isinstance(func, ast.Name):
                module, name = names.get(func.id, (None, func.id))
                if module and (name in _LEDGER.get(module, ()) or (module, name) in entry_names):
                    hits.add("%s.%s" % (module, name))
                elif name in _ALWAYS:
                    hits.add("?.%s" % name)
    return hits


def _layout(tree):
    """(module-level functions {name: def}, classes {name: {method: def}}) of ``tree``."""
    functions = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    classes = {n.name: {m.name: m for m in n.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
               for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
    return functions, classes


class _Resolver:
    """Where a call in the add-on goes, as far as the source says: a function of its module or one it imports
    (``f()``, ``module.f()``), a method of a named class (``ANGELO_OT_x.execute(self, ...)``), or, for a method called
    on an object whose type the source does not say (``controller.review_script``), every definition of that name
    when at most two places in the add-on define it. Calls on ``self`` are the class's own methods."""

    def __init__(self):
        self.trees = dict(sources())
        self.classifier = _OperatorClassifier(self.trees)
        self.layouts = {module: _layout(tree) for module, tree in self.trees.items()}
        self.aliases = {module: _aliases(tree, module) for module, tree in self.trees.items()}
        self.defined = {}
        for module, tree in self.trees.items():
            for name, functions in _functions(tree).items():
                self.defined.setdefault(name, []).extend((module, function) for function in functions)

    def classes(self, module):
        modules, names = self.aliases[module]
        found = {name: (module, methods) for name, methods in self.layouts[module][1].items()}
        for local, (other, name) in names.items():
            if other in self.layouts and name in self.layouts[other][1]:
                found[local] = (other, self.layouts[other][1][name])
        return found

    def targets(self, module, function):
        """(module, FunctionDef) of every function the calls in ``function`` may run (cached per function)."""
        cache = self.__dict__.setdefault("_target_cache", {})
        if id(function) not in cache:
            cache[id(function)] = self._targets(module, function)
        return cache[id(function)]

    def _targets(self, module, function):
        modules, names = self.aliases[module]
        classes = self.classes(module)
        out = []
        for call in (n for n in ast.walk(function) if isinstance(n, ast.Call)):
            func = call.func
            if isinstance(func, ast.Name):
                other, name = names.get(func.id, (module, func.id))
                if other in self.layouts and name in self.layouts[other][0]:
                    out.append((other, self.layouts[other][0][name]))
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                owner = func.value.id
                if owner in ("self", "cls"):
                    continue
                if owner in modules and modules[owner] in self.layouts:
                    found = self.layouts[modules[owner]][0].get(func.attr)
                    out += [(modules[owner], found)] if found else []
                elif owner in classes:
                    other, methods = classes[owner]
                    out += [(other, methods[func.attr])] if func.attr in methods else []
                elif len(self.defined.get(func.attr, ())) <= 2:
                    out += self.defined.get(func.attr, [])
            elif isinstance(func, ast.Attribute) and len(self.defined.get(func.attr, ())) <= 2:
                out += self.defined.get(func.attr, [])
        return out

    def operators(self):
        """(bl_idname, module, [method defs]) of every literal operator class."""
        for module in self.trees:
            for node in self.classifier.module_classes[module]:
                idname = _class_idname(node)
                if idname and self.classifier.is_operator_class(node):
                    yield idname, module, [item for item in node.body
                                           if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]


def grant_reach():
    """{bl_idname: sorted "grant code (via function)"} for every literal operator class whose own methods, or a function
    one call down (``_Resolver``), call grant code: the ledger's writes, Angelo's automatic scope, a chat's options, a
    grant entry. Method entries (``Controller.approve_tool``) count by name only when that name is defined once."""
    resolver = _Resolver()
    entry_names = entries()
    unique_methods = {name: module for module, name in entry_names if len(resolver.defined.get(name, ())) == 1}
    reach = {}
    for idname, module, methods in resolver.operators():
        hits = set(_grant_calls(methods, *resolver.aliases[module], entry_names, unique_methods))
        for method in methods:
            for other, function in resolver.targets(module, method):
                hits |= {"%s (via %s.%s)" % (hit, other, function.name) for hit in _grant_calls(
                    [function], *resolver.aliases[other], entry_names, unique_methods)}
        if hits:
            reach[idname] = sorted(hits)
    return reach


def grant_state_reach():
    """{bl_idname: sorted "module.function: keys"} for every literal operator class whose methods, or a function they
    call (``_Resolver``), write grant state (``grant_state_writers``, propagated to callers): an operator that writes
    grant state is a grant (break-it S1), unless it only narrows or puts back the person's own earlier grant."""
    resolver = _Resolver()
    writers = grant_state_writers(resolver)
    qualnames = {module: _qualnames(tree) for module, tree in resolver.trees.items()}
    reach = {}
    for idname, module, methods in resolver.operators():
        hits = set()
        for method in methods:
            for other, function in resolver.targets(module, method) + [(module, method)]:
                name = qualnames[other][id(function)]
                if (other, name) in writers:
                    hits.add("%s.%s: %s" % (other, name, ", ".join(writers[(other, name)])))
        if hits:
            reach[idname] = sorted(hits)
    return reach


# ---- State files: every name a path is built from where Angelo reads or writes files (break-it M4) ---------------

_FILE_SHAPE = re.compile(r"^\.?[^/\\:\s]*\.[A-Za-z][A-Za-z0-9]{0,8}$")
_NAMED = re.compile(r"(FILE|NAME|FOLDER|PREFIX|DIRECTORY|DIR|PATH)$")
# Filesystem calls and the arguments that are paths. Qualified where a bare name is also a string or list method.
_ALL_POSITIONAL = ("os.path.join", "joinpath", "Path", "PurePath", "PurePosixPath", "PureWindowsPath")
_FIRST = ("with_name", "with_suffix", "os.mkdir", "os.makedirs", "os.remove", "os.unlink", "os.rmdir", "os.listdir",
          "os.scandir", "os.path.exists", "os.path.isfile", "os.path.isdir", "shutil.rmtree", "atomic_json",
          "read_json", "write_json", "sqlite3.connect", "os.open", "io.open")
_FIRST_TWO = ("os.replace", "os.rename", "os.symlink", "os.link", "shutil.copy", "shutil.copy2", "shutil.copyfile",
              "shutil.copytree", "shutil.move")
_RESOURCE = ("user_resource", "resource_path", "system_resource")    # Blender's: (kind, path=...) -> a folder.
_TEMPORARY = ("mkdtemp", "mkstemp", "NamedTemporaryFile", "TemporaryDirectory")   # prefix=, suffix=, dir=.
_PRIVATE_API = ("allocate", "declare")   # private_roots: folders Angelo's own processes keep private state in.


def _relative_name(call):
    """The ``name`` opened relative to the first argument's directory or pinned root."""
    return call.args[1:2] + [keyword.value for keyword in call.keywords if keyword.arg == "name"]


def _path_arguments(node, metadata_locks=()):
    """The argument expressions of ``node`` that name a path, or []."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return [node.left, node.right]
    if not isinstance(node, ast.Call):
        return []
    name = ast.unparse(node.func)
    last = name.rsplit(".", 1)[-1]
    keywords = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}
    if name.endswith(_ALL_POSITIONAL):
        return list(node.args)
    if last in ("with_name", "with_suffix", "atomic_json", "read_json", "write_json") or name.endswith(_FIRST) \
            or name == "open":
        return node.args[:1] + [keywords[k] for k in ("file", "path") if k in keywords]
    if name.endswith(_FIRST_TWO):
        return node.args[:2] + [keywords[k] for k in ("src", "dst") if k in keywords]
    if last in _RESOURCE:
        return node.args[1:] + [keywords[k] for k in ("path",) if k in keywords]
    if last in _TEMPORARY:
        return [keywords[k] for k in ("prefix", "suffix", "dir") if k in keywords]
    if last in _PRIVATE_API:
        return list(node.args) + list(keywords.values())
    if name in metadata_locks:
        return _relative_name(node)
    return []


def _module_strings(tree):
    """{NAME: expression} of the module-level names whose value is a string, a tuple or list of them, or names."""
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for name, value in _assigned(node):
                if isinstance(value, (ast.Name, ast.Attribute)) or any(_text(sub) is not None
                                                                       for sub in ast.walk(value)):
                    out[name] = value   # A string, or made of strings or of other constants; never a number.
    return out


def _assigned(node):
    """(name, value) of an assignment, tuple unpacking included (``A, B = "a.json", "b.lock"``)."""
    for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
        if isinstance(target, ast.Name):
            yield target.id, node.value
        elif isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) \
                and len(target.elts) == len(node.value.elts):
            yield from ((name.id, value) for name, value in zip(target.elts, node.value.elts)
                        if isinstance(name, ast.Name))


def _builds_path(node):
    return any(isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.Div)
               or isinstance(sub, ast.Call) and ast.unparse(sub.func).endswith(_ALL_POSITIONAL) for sub in ast.walk(node))


def _local_value(node, assigned):
    return assigned.get(node.id, node) if isinstance(node, ast.Name) else node


def _local_file_calls(function, helpers):
    """Resolve preceding straight-line assignments to a file helper or its leaf name."""
    assigned = {}
    for statement in function.body:
        for call in ast.walk(statement):
            if isinstance(call, ast.Call):
                helper = ast.unparse(_local_value(call.func, assigned))
                if helper in helpers:
                    yield call, helper, assigned
        if isinstance(statement, (ast.Assign, ast.AnnAssign)) and statement.value is not None:
            assigned.update({name: _local_value(value, assigned) for name, value in _assigned(statement)})


def _windows_profile_file_names(module, tree):
    """The Windows store's ``_file`` and lease's ``_hold`` pass a leaf to the held root's ``file_into``."""
    _, classes = _layout(tree)
    for owner, helpers in (("WindowsProfileStore", {"self._file": 1}),
                           ("WindowsProfileLease", {"self.store._file": 1, "self._hold": 0})):
        for method in classes.get(owner, {}).values():
            site = "%s.%s.%s" % (module, owner, method.name)
            for call, helper, assigned in _local_file_calls(method, helpers):
                keywords = {keyword.arg: keyword.value for keyword in call.keywords}
                index = helpers[helper]
                leaf = call.args[index] if len(call.args) > index else keywords.get("name")
                if leaf is None:
                    continue
                leaf = _local_value(leaf, assigned)
                root = call.args[0] if call.args else keywords.get("root")
                # The exception follows the existing-entry sharing probe, including a local alias of the helper.
                if site == _FAB_CHROME_PROBE and helper == "self.store._file" and root is not None \
                        and ast.unparse(_local_value(root, assigned)) == "self._root" and _text(leaf) == "lockfile" \
                        and _probe_options(keywords):
                    yield leaf, site
                else:
                    yield leaf, None


def _probe_options(keywords):
    defaults = {"create": False, "write": False, "shared": False, "private": True}
    return all(name in defaults and isinstance(value, ast.Constant) and value.value is defaults[name]
               for name, value in keywords.items() if name not in {"root", "name"})


def _macos_profile_file_names(tree):
    """The atomic metadata replacement creates its temporary leaf relative to a held directory fd."""
    replace = _layout(tree)[0].get("_replace_at")
    if replace is None:
        return
    helpers = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            helpers.update((alias.asname or "os") + ".open" for alias in node.names if alias.name == "os")
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "os":
            helpers.update(alias.asname or "open" for alias in node.names if alias.name == "open")
    for call, _, assigned in _local_file_calls(replace, helpers):
        keywords = {keyword.arg: keyword.value for keyword in call.keywords}
        leaf = call.args[0] if call.args else keywords.get("path")
        if leaf is not None and "dir_fd" in keywords:
            yield _local_value(leaf, assigned)


class _Collector:
    """The keys an expression's path components name (see ``state_names``), across the add-on's modules."""

    def __init__(self):
        self.trees = dict(sources())
        self.strings = {key: _module_strings(tree) for key, tree in self.trees.items()}
        self.aliases = {key: _aliases(tree, key) for key, tree in self.trees.items()}
        self.metadata_locks = {}
        for module, (modules, names) in self.aliases.items():
            locks = {alias for alias, target in names.items() if target == ("connections", "metadata_lock")}
            locks.update(alias + ".metadata_lock" for alias, target in modules.items() if target == "connections")
            if module == "connections":
                locks.add("metadata_lock")
            self.metadata_locks[module] = locks

    def keys(self, module, node, literals=True, seen=None, out=None):
        """``out`` (a dict, key -> module) gains every name ``node`` is built from: a literal, the literal parts of an
        f-string, a concatenation or a ``%``/``format`` template, a conditional's branches, ``str()``/``fspath()`` of
        one, and the module-level constants it names, followed through names, imports, ``module.NAME`` and tuples.
        Never a subscript's key, a call's other arguments or an environment variable's name."""
        out = {} if out is None else out
        seen = set() if seen is None else seen
        modules, names = self.aliases[module]
        if _text(node) is not None:
            if literals and node.value.strip() and not node.value.startswith(" "):   # Not a message's tail.
                out.setdefault("path:" + node.value, module)
        elif isinstance(node, ast.JoinedStr):
            for part in node.values:
                self.keys(module, part.value if isinstance(part, ast.FormattedValue) else part, literals, seen, out)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
            self.keys(module, node.left, literals, seen, out)
            if isinstance(node.op, ast.Add):
                self.keys(module, node.right, literals, seen, out)
        elif isinstance(node, ast.IfExp):
            self.keys(module, node.body, literals, seen, out)
            self.keys(module, node.orelse, literals, seen, out)
        elif isinstance(node, (ast.Tuple, ast.List)):
            for element in node.elts:
                self.keys(module, element, literals, seen, out)
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "format":
            self.keys(module, node.func.value, literals, seen, out)
        elif isinstance(node, ast.Call) and ast.unparse(node.func) in ("str", "os.fspath", "fspath") and node.args:
            self.keys(module, node.args[0], literals, seen, out)
        elif isinstance(node, ast.Name):
            if node.id in self.strings[module]:
                self.constant(module, node.id, seen, out)
            elif node.id in names:
                self.constant(*names[node.id], seen, out)
        elif isinstance(node, ast.Attribute) and modules:
            owner = node.value.id if isinstance(node.value, ast.Name) else ast.unparse(node.value)
            if owner in modules:
                self.constant(modules[owner], node.attr, seen, out)
        return out

    def constant(self, module, name, seen, out):
        if (module, name) in seen or name not in self.strings.get(module, {}):
            return
        seen.add((module, name))
        out["%s.%s" % (module, name)] = module
        self.keys(module, self.strings[module][name], False, seen, out)

    def path_keys(self, module, tree):
        """Every key the path arguments anywhere in ``tree`` (a module or one function) name."""
        out = {}
        for node in ast.walk(tree):
            for argument in _path_arguments(node, self.metadata_locks[module]):
                self.keys(module, argument, out=out)
        return out

    def state_keys(self, module, tree):
        out = self.path_keys(module, tree)
        if module == "connections":
            # The ordinary lock path is built from a parameter whose default lives on the definition.
            lock = _layout(tree)[0].get("metadata_lock")
            if lock is not None:
                for parameter, default in zip(reversed(lock.args.args), reversed(lock.args.defaults)):
                    if parameter.arg == "name":
                        self.keys(module, default, out=out)
        if module == "fab_browser_profile_session_windows":
            for argument, site in _windows_profile_file_names(module, tree):
                if site:
                    for key in self.keys(module, argument):
                        out[site + ":" + key] = module
                else:
                    self.keys(module, argument, out=out)
        if module == "fab_browser_profile_allocation":
            for argument in _macos_profile_file_names(tree):
                self.keys(module, argument, out=out)
        return out


def state_names():
    """{key: module} of every name a state file could be written under: every path argument's names (``_Collector``)
    in every module, keyword paths included (``user_resource(..., path=STATE_FOLDER)``, ``mkdtemp(prefix=...)``).
    Also every module-level string named like a path or shaped like a file name, used or not, so a constant waiting
    for its first use is judged too."""
    collector = _Collector()
    found = {}
    for key, tree in collector.trees.items():
        found.update({name: module for name, module in collector.state_keys(key, tree).items() if name not in found})
        for name, value in collector.strings[key].items():
            text = _text(value)
            if (text is not None and (_NAMED.search(name) or _FILE_SHAPE.match(text))) or \
                    (text is None and _NAMED.search(name) and _builds_path(value)):
                found.setdefault("%s.%s" % (key, name), key)
    return found


# ---- Operators that write grant state are grants (break-it S1) ----------------------------------------------------

# A write: a call that creates, changes or removes a file or folder. Bare method names are judged with the path they
# write (a function must also build a path from grant state), so a string's replace never counts alone.
_WRITES = {"atomic_json", "write_json", "write_text", "write_bytes", "dump", "replace", "rename", "unlink", "remove",
           "rmtree", "rmdir", "mkdir", "makedirs", "touch", "copy", "copy2", "copyfile", "copytree", "move", "symlink"}


def _pure_names(tree):
    """Names a module binds to ``dataclasses``' functions (``from dataclasses import replace [as copy]``): a call of one
    copies a value and writes nothing, though ``replace`` is also ``os.replace``'s name."""
    return frozenset(alias.asname or alias.name for node in ast.walk(tree)
                     if isinstance(node, ast.ImportFrom) and node.module == "dataclasses" for alias in node.names)


def _text_substitution(node):
    """``text.replace("a", "b"[, n])``: a string method, told apart from a path's or a module's ``replace`` by its
    first two arguments, both string literals (any other ``replace(a, b)`` may move a file and counts as a write)."""
    return (isinstance(node.func, ast.Attribute) and node.func.attr == "replace" and len(node.args) >= 2
            and all(isinstance(arg, ast.Constant) and isinstance(arg.value, str) for arg in node.args[:2]))


def _writes(function, pure=frozenset()):
    """Whether ``function`` writes a file: a call of a writing name, or ``open`` in a writing mode. ``pure``: names its
    module binds to functions that write nothing (``_pure_names``)."""
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if isinstance(node.func, ast.Name) and name in pure or _text_substitution(node):
                continue
            if name in _WRITES:
                return True
            if name == "open":   # open(path, "w") or path.open("a"): a mode that writes.
                modes = [_text(arg) for arg in node.args] + [_text(k.value) for k in node.keywords if k.arg == "mode"]
                if any(mode and set(mode) & set("wax+") for mode in modes):
                    return True
    return False


def _qualnames(tree):
    """{id(function node): "Class.method" or "function"} of every function in ``tree``."""
    out = {}

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, prefix + child.name + ".")
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out[id(child)] = prefix + child.name
                visit(child, prefix + child.name + ".<locals>.")
            else:
                visit(child, prefix)
    visit(tree, "")
    return out


def _self_paths(collector, module, cls):
    """{attribute: keys} of the paths a class keeps on ``self`` (``self.path = directory / NAME``), followed through
    other attributes it builds them from (``self.lock = self.path.with_name(...)``)."""
    found = {}
    assignments = [(node.targets[0].attr, node.value) for node in ast.walk(cls) if isinstance(node, ast.Assign)
                   and isinstance(node.targets[0], ast.Attribute) and getattr(node.targets[0].value, "id", "") == "self"]
    for _round in range(3):   # Attributes built from attributes, a few deep.
        for attribute, value in assignments:
            keys = set(collector.path_keys(module, ast.Expression(value)))
            keys |= {key for node in ast.walk(value) if isinstance(node, ast.Attribute)
                     and getattr(node.value, "id", "") == "self" for key in found.get(node.attr, ())}
            if isinstance(value, ast.BinOp) or _text(value) is not None or isinstance(value, ast.Call):
                keys |= set(collector.keys(module, value))
            found[attribute] = found.get(attribute, set()) | keys
    return found


def grant_state_writers(resolver=None):
    """{(module, function name): sorted GRANT_STATE keys} of every function that writes a path built from grant state:
    in its own body, or kept on ``self`` by its class (a store's ``save`` writing ``self.path``); and, to a fixpoint,
    every function that calls one (``_Resolver``). Not followed: a write through an object whose path arrives as an
    argument (a chat's session writer), which the operators' own reasons judge by hand."""
    collector, resolver = _Collector(), resolver or _Resolver()
    grant = set(GRANT_STATE)
    writers = {}
    qualnames = {module: _qualnames(tree) for module, tree in resolver.trees.items()}
    for module, tree in resolver.trees.items():
        owners = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                paths = None
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        owners[id(item)] = (node, lambda node=node: _self_paths(collector, module, node))
        cache, pure = {}, _pure_names(tree)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not _writes(node, pure):
                continue
            keys = set(collector.path_keys(module, node))
            owner = owners.get(id(node))
            if owner is not None:
                if id(owner[0]) not in cache:
                    cache[id(owner[0])] = owner[1]()
                used = {sub.attr for sub in ast.walk(node) if isinstance(sub, ast.Attribute)
                        and getattr(sub.value, "id", "") == "self"}
                keys |= {key for attribute in used for key in cache[id(owner[0])].get(attribute, ())}
            if keys & grant:
                writers.setdefault((module, qualnames[module][id(node)]), set()).update(keys & grant)
    changed = True
    while changed:   # A caller of a writer writes what it writes.
        changed = False
        for module, tree in resolver.trees.items():
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                gained, own = set(), (module, qualnames[module][id(node)])
                for other, function in resolver.targets(module, node):
                    gained |= writers.get((other, qualnames[other][id(function)]), set())
                if gained - writers.get(own, set()):
                    writers.setdefault(own, set()).update(gained)
                    changed = True
    return {key: sorted(value) for key, value in writers.items()}
