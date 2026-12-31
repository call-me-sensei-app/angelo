# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""v4.1.0 feature search synonyms (NO_NUMPY_OK, zero impact on prompt byte ceilings)."""

V410_FEATURE_SYNONYMS = {
    **{k: ("procedural_motion", "animator_pack") for k in (
        "procedural_motion", "walk_cycle", "run_cycle", "gait", "gesture", "inbetween", "ajian", "emote",
        "arrive", "arrival_time", "arrival_seconds", "curved_path", "auto_scene", "stair_climb",
        "stairs_locomotion", "descending_stairs", "procedural_jump", "ballistic_jump",
        "terrain_foot_placement", "compose_traversal", "traversal_animation", "foot_placement",
    )},
    **{k: ("matsynth_pbr", "pbr_paint", "openpbr_fx") for k in (
        "matsynth", "infinite_pbr", "toksvig", "detail_grain", "angelo_solid", "angelo_earth",
        "angelo_snow", "angelo_cloth", "sawn_wood", "cable_knit", "fair_isle",
    )},
    **{k: ("hair_salon", "hair_guide_cage", "stylized_hair") for k in (
        "hair_salon", "haircut", "perm", "blow_dry", "hair_dye", "ponytail", "twin_tails", "virtual_hairdressing",
    )},
    **{k: ("hair_guide_cage", "hair_salon", "stylized_hair") for k in (
        "guide_cage", "hair_guide_cage", "coupled_hair_guides", "procedural_hairstyle", "hair_overlap_order",
        "overlap_order", "crown_part", "part_x_mm", "front_edge_mm", "root_lift_pct", "layer_spacing_mm",
        "side_back_length_mm", "anime_bob", "side_swept_bob", "hime_cut", "wolf_shag", "hair_4view",
        "前髪", "横髪", "後ろ髪", "もみあげ", "分け目", "頭頂の分け目", "重なり順", "層の間隔",
        "プロシージャル髪", "髪形ガイド", "刘海", "鬓角", "发缝", "头发分层", "앞머리", "가르마",
    )},
    **{k: ("hair_semantic_diff", "stylized_hair") for k in (
        "hair_diff", "semantic_diff", "lock_id", "patch_lock", "strand_gizmo", "concept_art_hair",
    )},
    **{k: ("snow_environment", "weathering", "sky") for k in (
        "snow", "snow_tracks", "footprints", "snowdrifts", "sastrugi", "snowfall", "spindrift",
        "snow_cap", "ice_halo", "sundog", "parhelia", "whiteout", "blizzard", "winter",
    )},
    **{k: ("level_blockout", "game_dev") for k in (
        "greybox", "graybox", "blockout", "level_design", "traversal", "jump_arc", "mantle",
        "player_metrics", "scale_dummy", "ld_marker", "grid_material", "csg_blockout",
    )},
    **{k: ("sewing_gather_folds", "garment_studio") for k in (
        "gather_folds", "sewing_folds", "lazy_folds", "ruching", "shirring", "pleat_gather", "loose_sewing",
        "gathered_skirt", "skirt_gather", "bridge_rims", "surface_tucks", "tuck_folds", "pleats", "ruffles",
        "peplum", "cinch",
    )},
    **{k: ("flex_folds", "garment_studio") for k in (
        "flex_folds", "clothing_creases", "pose_creases", "dynamic_folds", "bend_wrinkles",
        "stockings_stretch", "sheer_tights", "pantyhose", "nylon", "latex_creases",
        "knee_wrinkles", "elbow_creases", "black_fabric_creases",
        "resting_wrinkles", "hide_wrinkles", "vrchat_folds", "stretch_translucency",
    )},
    **{k: ("cine_camera", "light_mixer", "camera_look") for k in (
        "cine_camera", "weighted_camera", "bloodgrip", "whip_pan", "steadicam", "camera_crane",
        "camera_dolly", "fpv_camera", "camera_handoff", "camera_audit", "focus_pull",
        "cinema_lens", "anamorphic_lens", "camera_footsteps", "camera_critic",
        "cut_continuity", "180_degree_rule", "jump_cut", "pan_stutter", "shot_framing",
        "trinity", "arm_car", "low_stabilizer", "kerb_smoothing", "curb_smoothing",
        "kerb_lift", "ots", "over_shoulder", "audit_storyboard",
    )},
    **{k: ("puppet_25d", "anime_toolkit") for k in (
        "camera_flatten", "wide_angle", "wide_angle_face", "face_distortion", "perspective_flatten",
        "uso_parse", "depth_squash", "guilty_gear_flatten", "telephoto_face", "lens_distortion_face",
    )},
    **{k: ("node_auto_layout",) for k in (
        "node_layout", "node_auto_layout", "arrange_nodes", "auto_arrange", "spread_nodes",
        "tidy_nodes", "node_overlap", "left_to_right_nodes", "organize_nodes", "clean_node_graph",
        "node_editor_layout", "stacked_nodes", "overlapping_nodes", "nodes_sit_on_top_of_each_other",
        "overlapping", "stacked", "arrange", "spread",
    )},
    **{k: ("exact_ipc_physics", "jolt_rigid_body", "garment_studio", "v27_physics") for k in (
        "ipc", "exact_ipc", "ipc_cloth", "ipc_physics", "physika", "finite_cell", "volumetric",
        "volumetric_soft_body", "soft_body", "softbody", "gummy", "gummy_bear", "inflatable",
        "balloon", "pillow_pressure", "pneumatic", "bake_modifier", "bphys", "cosserat",
        "cosserat_hair", "zero_intersection", "cloth_bake", "soft_body_bake", "ipc_bake", "tear_strength",
    )},
    **{k: ("jolt_rigid_body", "v27_physics", "fracture_damage") for k in (
        "jolt", "jolt_physics", "jolt_rigid_body", "jolt_bake", "rigid_body", "rigid_bodies", "rigid",
        "rigid_body_bake", "rigid_body_world", "animated_rigid_body", "physics_bake",
        "bonded_destruction", "structural_destruction", "destruction", "fracture", "shatter", "debris",
        "rubble", "demolition", "breakable_constraints", "bullet_replacement",
        "fast_rigid_body", "dominoes", "wrecking_ball", "shard_collision", "concave_rigid_body",
    )},
    **{k: ("interactive_lessons", "learn") for k in (
        "interactive_lesson", "interactive_tutorial", "guided_lesson", "watch_or_take_over",
        "offline_tutorial", "control_spotlight", "highlight_control", "list_controls",
        "teachable_controls", "show_me", "practice_scene", "starter_lesson", "step_by_step_tutorial",
    )},
    **{k: ("hair_panel_workflow", "stylized_hair") for k in (
        "panel_sculpt", "shape_panel", "soft_falloff_panel", "hair_drawing_panel", "panel_marker",
        "paint_strand", "outline_fill", "hair_sketch_plan", "hair_reference_sketch", "migrate_subassembly",
        "fluffy_tail", "hair_tail_migrate", "head_proxy", "anime_head_proxy", "compile_panel_strands",
    )},
    **{k: ("animator_pack",) for k in (
        "live_soft_ik", "soft_ik", "knee_pop", "arm_antipop", "elbow_pop", "limb_antipop",
        "limb_hud", "extension_hud", "limb_extension", "hyperextension", "joint_snap", "jitter_damp",
        "pivot_bank", "pose_pivot", "temp_pivot", "contact_pivot", "heel_toe", "foot_roll",
        "foot_roll_pivot", "foot_roll_presets", "sparse_pivot", "sparse_fit", "sparse_bake",
        "mynarig", "hand_key", "hand_keying",
    )},
    **{k: ("motion_ref_deck", "animator_pack") for k in (
        "plumb_line", "grayscale", "greyscale", "grayscale_ref", "bw_ref", "value_check",
        "beat_note", "beat_notes", "composition_guide", "scrub_strip", "movespirit", "ab_loop", "draw_over",
    )},
    **{k: ("face_temporal_smooth", "face_expressions", "animator_pack") for k in (
        "face_jitter", "remove_jitter", "gnm_jitter", "face_smooth", "face_smoothing",
        "facial_smooth", "facial_smoothing", "adaptive_face_smooth", "stabilize_face",
        "stabilize_face_animation", "blink_safe_smooth", "blink_safe", "dejitter_face",
        "face_dejitter", "face_temporal_smooth", "gnm_params_npz", "params_npz_path",
        "gnm_npz", "face_stabilize", "revert_face",
    )},
    **{k: ("sparse_apic_fluid", "v30_fluids") for k in (
        "apic", "apic_liquid", "sparse_apic", "espresso_pour", "coffee_pour", "pour_sim", "liquid_pour",
        "pour_stream", "surface_tension", "capillary", "crema", "surface_bubbles", "micro_foam",
        "bfecc_steam", "maccormack_steam", "steam_plume", "million_particles", "mgpcg",
        "usd_liquid_cache", "honey_drip", "milk_pour", "champagne_fizz",
    )},
    **{k: ("gnm_portrait_head", "char_studio") for k in (
        "snaphead", "portrait_head", "multi_photo_head", "side_profile_head", "skin_pbr",
        "skin_pbr_bake", "bake_skin_pbr", "head_sliders_mm", "millimeter", "millimeter_sliders",
        "face_sliders", "mm_sliders", "edit_sliders_mm", "list_sliders", "keep_sliders",
        "head_history", "history_revert", "inspect_head", "facial_hair", "groom_facial_hair",
        "beard", "mustache", "stubble", "eyebrows", "eyelashes", "eyebrows_3d", "eyelashes_3d",
        "beard_strands", "stubble_strands", "anchored_facial_hair", "jaw_width_mm",
        "chin_length_mm", "ear_size_mm",
    )},
    **{k: ("anisotropic_scratches", "weathering", "pbr_paint") for k in (
        "anisotropic_scratches", "micro_scratches", "microscratches", "scratches", "swirl_marks",
        "clearcoat_swirls", "circular_polish", "fine_wipe", "brushed_finish", "turned_metal",
        "heavy_scuff", "wiped_glass", "directional_scratches", "surface_imperfections",
        "angelo_scratches", "anisotropy_map", "khr_materials_anisotropy",
    )},
    **{k: ("yarn_tailoring", "garment_studio", "exact_ipc_physics") for k in (
        "yarn_weave", "3d_yarn", "woven_threads", "warp_weft", "fiber_cloth", "micro_weave",
        "knife_pleats", "box_pleats", "inverted_box_pleats", "accordion_pleats", "folded_pleats",
        "pleat_style", "fold_memory", "crease_memory", "cloth_sweep", "param_sweep", "drape_sweep",
        "stiffness_sweep", "sweep_grid", "yarn_curves", "knit_loops", "hem_stripes_yarn",
    )},
    **{k: ("toumeikan_anime", "anime_toolkit", "puppet_25d", "stylized_hair") for k in (
        "through_bangs", "translucent_bangs", "see_through_bangs", "eye_through_hair",
        "lash_through_hair", "brow_through_hair", "toumeikan", "translucent_anime",
        "lineless_anime", "anime_film", "bone_radial_normals", "bone_radial",
        "hair_normal_proxy", "head_bone_normals", "ridge_safe_rim", "backlit_anime",
        "pom_hair", "hair_parallax", "toumeikan_pom", "skin_bleed",
        "multi_elevation_sdf", "rgb_face_sdf", "sazin", "dust_of_the_simulacrum",
        "透過前髪", "透明感", "ボーン法線", "砂塵ノ中デ",
    )},
    **{k: ("vrm_export",) for k in (
        "vrm_humanoid", "create_vrm_model", "create_vrm_humanoid", "vrma_import", "import_vrma",
        "vrma_export", "export_vrma", "vrm_studio", "vrm_studio_ops", "mtoon", "springbone",
        "mtoon_preview", "mtoon_roundtrip", "vrm_gizmos", "springbone_colliders",
        "expression_preview", "per_joint_springs", "vrm_addon",
    )},
    **{k: ("parametric_character", "char_studio", "garment_studio", "anime_toolkit") for k in (
        "coupled_character", "coupled_recipe", "body_fat", "cross_section_table", "cross_sections_mm",
        "face_curves", "art_traced_face", "star_pupil", "heart_pupil", "idol_star",
        "multitier_skirt", "multi_tier_skirt", "idol_skirt", "petticoat_tiers", "tier_preset",
        "costume_trim", "haberdashery", "ribbon_bow", "braided_cord", "epaulette_fringe",
        "lace_ruffle", "star_ornament", "barycentric_anchor", "darboux_anchor",
        "secondary_chains", "radial_skirt_bones", "skirt_spring_bones", "coat_tail_bones",
        "ribbon_bones", "thigh_colliders", "kawaii_physics", "vrmc_springbone",
    )},
    **{k: ("robust_weight_transfer", "skin_voxel", "cloth_refit") for k in (
        "robust_weight_transfer", "weight_transfer", "weight_inpaint", "weight_inpainting",
        "harmonic_inpaint", "transfer_weights", "skin_weight_transfer", "inpaint_mask",
        "transfer_mask", "double_wall_weights", "lining_weights", "clothing_weights",
        "garment_weights", "robust_inpaint", "data_transfer_weights",
        "copy_weights", "copy_skin_weights", "skin_transfer", "armpit_bleed", "cloth_weights",
        "ウェイト転送", "スキニング転送", "权重传递", "蒙皮权重", "骨骼權重轉移", "웨이트_전송", "웨이트_전달",
    )},
    **{k: ("pose_gallery_3d", "ref_sandbox", "animator_pack") for k in (
        "pose_gallery", "pose_bank", "starter_poses", "3d_poses", "pose_presets", "pose_reference",
        "duo_pose", "two_character_pose", "couple_pose", "holding_hands", "contrapposto",
        "ref_pack", "pass_pack", "multi_angle_pack", "depth_pass", "depth_map", "line_art_pose",
        "controlnet_pose", "pose_my_character", "photo_to_pose", "pose_from_photo", "image_to_pose",
        "inspect_pose", "pose_quality", "mannequin_pose",
        "姿势库", "人偶姿势", "双人姿势", "深度图", "线稿", "照片转姿势", "ポーズ集", "デッサン人形",
    )},
    **{k: ("tailor_airflow_ipc", "exact_ipc_physics", "v27_physics", "garment_studio") for k in (
        "two_way_airflow", "coupled_airflow", "airflow", "air_sim", "wind_tunnel", "hair_dryer",
        "wind_nozzle", "mesh_nozzle", "flow_view", "bake_flow_view", "streamlines", "airflow_slice",
        "physics_recipe", "inspect_recipe", "inspect_flow", "domain_preview",
        "tailor_mode", "tailor", "seam_picker", "suggest_seams", "apply_seam", "tailor_inspect",
        "seam_allowance", "seam_allowance_set", "pressed_open", "felled_seam", "french_seam",
        "seam_fold", "finished_view", "topstitch", "topstitch_remove", "trim_tack", "trim_tack_remove",
        "start_from_frame", "back_to_first_start", "layered_dressing", "check_fit_slide", "hold_waist",
        "multipass_ipc", "adaptive_cloth", "refine_shells", "restore_coarse_mesh", "fold_refinement",
        "red_green_subdivide", "clear_flow_view", "sim_pipeline", "sim_nodes", "angelo_sim_node_tree",
        "inspect_pipeline", "validate_pipeline", "patch_pipeline", "plan_simulation", "inspect_result",
        "compare_results", "restore_result",
    )},
    **{k: ("session_inherit",) for k in (
        "session_inherit", "continue_in_new_chat", "inherit_chat", "crash_recovery", "crash_continuity",
        "session_continuity", "recover_auto_save", "recover_last_session", "handoff", "chat_handoff",
        "会话继承", "继续新对话", "继承上下文", "崩溃恢复", "セッション引き継ぎ", "세션_이어가기",
    )},
    **{k: ("volumetric_mesh_to_hair", "hair_card_studio", "v27_char") for k in (
        "anyhair", "volumetric_hair", "volumetric_groom", "mesh_to_hair", "beard_mesh", "facial_hair_mesh",
        "anime_blades", "anime_hair_cards", "vroid_blades", "realistic_cards", "cards_v2",
        "curves_to_anime", "curves_to_anime_blades", "curves_to_cards", "prefab_scalp", "fit_prefab_scalp",
        "maya_xgen", "xgen", "export_xgen", "xgen_guides", "cubic_groom",
        "发片", "发丝", "头发", "毛发", "胡须",
        "二次元发片", "二次元卡片", "二次元风格的发片", "二次元头发", "真实发丝转发片", "真实发丝转二次元",
        "发丝转二次元", "网格转毛发", "胡须网格", "毛发卡片",
        "アニメ髪カード", "ヘアカード", "アニメ風のヘアカード", "リアルな髪", "髪の毛",
    )},
    **{k: ("visual_diagnostics", "char_precision") for k in (
        "visual_diagnostics", "visual_qa", "opencv_qa", "opencv", "contact_sheet", "multi_angle_sheet",
        "turnaround_sheet", "diff_heatmap", "pixel_diff", "before_after", "against", "silhouette_mask",
        "silhouette", "bw_silhouette", "isolate_view", "part_isolation", "hotspot_crop", "defect_zoom",
        "hotspot", "front_left", "front_right", "back_left", "back_right",
        "视觉验收", "差异热力图", "黑白轮廓", "多角度对比", "局部放大", "シルエット", "差分ヒートマップ",
    )},
}


def guide_sparse_apic_fluid() -> str:
    """Concise single-topic guide for Sparse GPU APIC Liquids, 3-Part Surface Bubbles & BFECC Steam."""
    return (
        "# Sparse-Tiled GPU APIC Liquids, 3-Part Surface Bubbles & BFECC Steam\n\n"
        "Prefer Angelo's native `bf_intern_angelo_gpu_sim` actions (`fluid_liquid_sim`, `fluid_whitewater_sim`, "
        "`fluid_vdb_sequence`, `sim_cache_manage`) over stock Blender Mantaflow Python scripts.\n\n"
        "## Cross-Platform Backends & Pressure Solvers\n"
        "- **macOS**: Apple Metal (`PCG_RBGS` zero-sync GPU SSOR-PCG) + parallel C++17 CPU (`MGPCG`).\n"
        "- **Windows & Linux**: NVIDIA CUDA / AMD HIP (`PCG_RBGS`) + parallel C++17 CPU (`MGPCG`).\n"
        "- **Intel oneAPI**: runs parallel CPU in `backend='AUTO'` and explicitly refuses `backend='ONEAPI'` "
        "(`BACKEND_UNAVAILABLE`). Zero NVIDIA Warp or external runtime dependencies.\n"
        "- Preflight read-only anytime: `fluid_liquid_sim(operation='INSPECT_APIC')` or "
        "`angelo_query(queries=[{'kind': 'SYSTEM_READINESS'}])` -> `optional_backends.sparse_apic_fluid`.\n\n"
        "## 1. Preset-First Liquid Pour (`fluid_liquid_sim`)\n"
        "All 5 named presets (`ESPRESSO_POUR`, `WATER_SPLASH`, `HONEY_DRIP`, `MILK_POUR`, `CHAMPAGNE_FIZZ`) "
        "auto-configure vessel scale, domain bounds, inflow nozzle, cell size, viscosity, and surface tension when "
        "nullable overrides are omitted. Choose `quality_tier`: `DRAFT` | `PREVIEW` | `FINAL` | `HERO`.\n"
        "- Minimal call: `{kind:'fluid_liquid_sim', target:null, parameters:{preset:'ESPRESSO_POUR', "
        "quality_tier:'PREVIEW', cache_sequence:true, alias:'cup'}}`.\n"
        "- Outputs: animated `.usdc` (`MeshSequenceCache` with native USD `velocities` for Cycles motion blur), "
        "Geometry Nodes `Angelo_PoolSmooth`, spawned ceramic/glass vessel (`spawn_container=true`), and "
        "EEVEE = Cycles liquid shader. `AUTO` routes to `APIC_SPARSE` for any preset, tier, pour, vessel, "
        "surface tension, sequence cache, `cell_size_m`, or `particle_count >= 4096`.\n\n"
        "## 2. Same-Program Atomic Chaining (`$alias`)\n"
        "Chain Liquid -> 3-Part Surface Bubbles -> Coupled BFECC Steam inside ONE `angelo_scene_program`:\n"
        "1. `fluid_liquid_sim`: `preset='ESPRESSO_POUR', cache_sequence=true, alias='cup'`\n"
        "2. `fluid_whitewater_sim`: `liquid_object='$cup', bubble_mode='SURFACE_BUBBLES', bubble_count=95, speck_count=320`\n"
        "   (3-part outward-normal meniscus collar + recessed bowl + Fresnel dome + drifting crema specks)\n"
        "3. `fluid_vdb_sequence`: `sim_mode='STEAM_PLUME', advection_mode='BFECC', liquid_object='$cup', "
        "fast_volume_shading=true` (soft white steam, `material_blackbody=false`, auto-fitted cup domain, "
        "correct `frame_offset=frame_start-1`, Undo-journaled Cycles volume tuning)\n\n"
        "## 3. Explicit Failure Codes & Cache Lifecycle\n"
        "- Refusals are explicit (never silent truncation): `TILE_CAPACITY_EXCEEDED` (raise `max_tiles` or coarsen "
        "`cell_size_m`), `DOMAIN_LIMIT_EXCEEDED` (> 512 cells/axis), `BACKEND_UNAVAILABLE`, `EMPTY_SIMULATION`.\n"
        "- `mode='PREVIEW'` runs a fast bounded preview (<= 4 frames, zero disk writes).\n"
        "- Manage caches transactionally via `sim_cache_manage` (`INSPECT` | `VERIFY` | `RELOCATE` | `CLEAR`).\n"
    )


def guide_vrm_vrma() -> str:
    """Concise single-topic guide for Native VRM 1.0/0.x & VRMA Avatar Studio."""
    return (
        "# Native VRM 1.0/0.x & VRMA Avatar Studio in Angelo\n\n"
        "Prefer Angelo's typed native `vrm_studio_ops` scene-program verb and headless `.vrm`/`.vrma` I/O "
        "(zero third-party add-ons, identical across macOS, Windows, and Linux).\n\n"
        "## 1. Fastest Typed Agent Routes (`vrm_studio_ops` inside `angelo_scene_program`)\n"
        "- **Read-only inspection & validation**:\n"
        "  - `{kind:'vrm_studio_ops', target:null, parameters:{operation:'INSPECT'}}`\n"
        "  - `{kind:'vrm_studio_ops', target:null, parameters:{operation:'VALIDATE', spec_version:'1.0'}}` (returns structured findings + fixes, `vrm_ready`, `vrma_ready`).\n"
        "- **Create canonical 55-bone T-pose VRM Humanoid starter**:\n"
        "  - `{kind:'vrm_studio_ops', target:null, parameters:{operation:'CREATE_HUMANOID', name:'AvatarRig', height:1.65, alias:'rig'}}`\n"
        "- **Import / Export VRM & VRMA**:\n"
        "  - `vrm_studio_ops(operation='IMPORT_VRM', filepath='avatar.vrm', apply_mtoon=true, alias:'rig')`\n"
        "  - `vrm_studio_ops(operation='IMPORT_VRMA', armature='$rig', filepath='walk.vrma', action_mode='STASH'|'REPLACE'|'NEW_LAYER', apply_expressions=true, apply_look_at=true)`\n"
        "  - `vrm_studio_ops(operation='EXPORT_VRM', armature='$rig', filepath='out.vrm', spec_version='1.0'|'0.0')` (supports `dry_run=true`)\n"
        "  - `vrm_studio_ops(operation='EXPORT_VRMA', armature='$rig', filepath='clip.vrma', export_expressions=true, export_look_at=true)` (supports `dry_run=true`)\n"
        "- **Authoring & Physics**:\n"
        "  - `AUTO_SETUP` (idempotent fill-missing by default; pass `reset=true` to rebuild)\n"
        "  - `SET_METADATA` (title, version, authors, license/permissions, LookAt, thumbnail)\n"
        "  - `CONFIGURE_HUMANOID` (`bones:{hips:'Hips', ...}`), `CONFIGURE_EXPRESSION` (preset/custom + baseline-preserving preview), "
        "`CONFIGURE_SPRING` (`UPSERT_CHAIN`/`UPSERT_COLLIDER` in canonical VRM 1.0 Y-up space), `CONFIGURE_MTOON` (live EEVEE NPR = Cycles Toon update)\n"
        "  - `BAKE_SPRINGS` (`bake_mode='NEW_LAYER'|'REPLACE_RANGE'`, automatically excludes humanoid bones, transactional rollback on error)\n\n"
        "## 2. Direct Headless & Engine I/O Routes\n"
        "- **Background / Server MCP**: `angelo_import_file(file='avatar.vrm'|'clip.vrma')` and `angelo_export_file(format='VRM'|'VRM0'|'VRMA', output='out.vrm')`.\n"
        "- **Scene-Program Managed Asset I/O**: `asset_import(path='avatar.vrm', format='VRM'|'VRMA')` and `asset_export(path='out.vrm', format='VRM'|'VRM0'|'VRMA')`.\n"
        "- **Verified Engine Export**: `angelo_engine_export(target='UNITY'|'GODOT'|'UNREAL', format='VRM'|'VRM0'|'VRMA', output='engine/avatar.vrm')`.\n\n"
        "## 3. Coordinate & Spec Guarantees\n"
        "- All stored VRM offsets, collider endpoints, LookAt offsets, and gravity vectors use canonical VRM 1.0 coordinates (`+X` left, `+Y` up, `+Z` forward).\n"
        "- VRM 1.0 `VRMC_materials_mtoon` and VRM 0.x `materialProperties` preserve `baseColorFactor`, alpha `OPAQUE`/`MASK`/`BLEND`, emissive color+strength+texture, `shadingShiftTexture`, UV animation, optional `shadeMultiplyTexture`, and sampler filters losslessly.\n"
        "- `EXPORT_VRMA` captures the clean rest skeleton regardless of frame-0 pose and exports humanoid bone rotations, hips translation, expression X-translation tracks, and LookAt quaternion tracks.\n"
    )


def guide_jolt_physics() -> str:
    """Concise single-topic guide for Jolt 5.6 Multi-Threaded Rigid Bodies & Bonded Structural Destruction."""
    return (
        "# Jolt 5.6 Multi-Threaded Rigid Bodies & Bonded Structural Destruction\n\n"
        "Prefer Angelo's native `bf_intern_angelo_jolt` engine (`multiphysics_coupled_sim` and `material_fracture_sim`) "
        "over single-threaded stock Bullet baking across macOS, Windows, and Linux (including `angelo-server:cpu`).\n\n"
        "## 1. Preflight Read-Only Inspection (`INSPECT_JOLT`)\n"
        "- `{kind:'multiphysics_coupled_sim', target:scene_handle, parameters:{operation:'INSPECT_JOLT'}}`\n"
        "- Reports Jolt version/ABI/threads, active/passive/kinematic/disabled counts, concave dynamic auto-decomposition, "
        "negative-scale objects, unresolved constraints, estimated `.bphys` cache size, warnings, and `recommended_action`.\n"
        "- Also surfaced live via `angelo_query(queries=[{'kind':'SYSTEM_READINESS'}])` -> `optional_backends.jolt_rigid_body`.\n\n"
        "## 2. Drop-In Rigid Body World Baker (`BAKE_WORLD`)\n"
        "- `{kind:'multiphysics_coupled_sim', target:scene_handle, parameters:{operation:'BAKE_WORLD', bake_mode:'POINT_CACHE'|'KEYFRAMES'|'APPLY_FRAME', use_ccd:false, decompose_concave:true, bonded_destruction:false}}`\n"
        "- `POINT_CACHE` writes native Blender 5.3 `.bphys` files (`PTCACHE_TYPE_RIGIDBODY`) and binds `scene.rigidbody_world.point_cache` "
        "(staged `PREVIEW` writes zero files on disk; `COMMIT` writes atomically with full Undo rollback).\n"
        "- `KEYFRAMES` bakes non-destructive copy-on-write 6-DOF Actions (preserving pre-existing drivers/NLA/Actions) and sets `rbo.kinematic=True` for reliable playback (reversible via `angelo.jolt_reset_rest`).\n"
        "- Supports animated `rbo.kinematic` handoffs, `lock_location`/`lock_rotation` DOF locks, 20-bit collision collections (including mask `0`), negative-scale winding correction, metric `COMPOUND` children, and all 8 Blender constraint types (`FIXED`, `POINT`, `HINGE`, `SLIDER`, `PISTON`, `GENERIC`, `GENERIC_SPRING` linear+angular, `MOTOR`) with substep-invariant breaking.\n\n"
        "## 3. Standalone Rigid Simulation & Bonded Structural Destruction\n"
        "- Standalone rigid bodies: `multiphysics_coupled_sim(operation='SIMULATE', solver_mode='JOLT', rigid_objects=[...], frames=48, bonded_destruction=true, glue_strength_mpa=2.0, impact_point=[...], impact_impulse_ns=400.0)`.\n"
        "- Material-aware Voronoi fracture + Jolt bonded stress graph: `material_fracture_sim(target=mesh, material_type='CONCRETE_RUBBLE'|'GLASS_RADIAL'|'WOOD_SPLINTERS'|'VORONOI_UNIFORM', solver_mode='JOLT', shard_count=20, sim_frames=24, separate_shards=true, bake_keyframes=true)` (preserves intact source mesh and copies materials/UVs/interior attributes onto shards).\n"
    )


def guide_tailor_airflow_ipc() -> str:
    """Concise single-topic guide for Two-Way Coupled Airflow, Tailor Craft & Multi-Pass Adaptive IPC."""
    return (
        "# Two-Way Coupled Airflow, Tailor Mode Craft & Multi-Pass Adaptive IPC\n\n"
        "Native cross-platform physics & tailoring extensions across macOS (Metal+CPU), Windows & Linux (CUDA+HIP+oneAPI+CPU; "
        "Intel oneAPI uses native oneAPI ABI v3 when its companion plugin is available, or falls back to CPU in `AUTO` and refuses explicit `ONEAPI` when unavailable) "
        "on existing scene-program verbs (`multiphysics_coupled_sim`, `deformable_physics_sim`, `garment_pattern_graph`, "
        "`garment_procedural_shell`, `hair_dynamics_sim`).\n\n"
        "## 1. Native Two-Way Coupled Airflow, Nozzles, Flow View & Safe Recipes\n"
        "- Preflight readiness: `angelo_query(queries=[{\"kind\": \"SYSTEM_READINESS\"}])` -> `components.native_backends.coupled_airflow_native` (default) or `components.optional_backends.coupled_airflow_native` (`verbose=True`).\n"
        "- Read-only ops: `multiphysics_coupled_sim(operation='INSPECT_RECIPE'|'DOMAIN_PREVIEW'|'INSPECT_FLOW', airflow={...})`.\n"
        "- Presets: `GENTLE_BREEZE`, `HAIR_DRYER`, `SPINNING_FAN`, `WIND_TUNNEL`, `WAKE_BLAST`, `CUSTOM`.\n"
        "- Nozzles: `CONE`, `DISK`, `SLOT`, and closed watertight `MESH` (`velocity_space='LOCAL'|'WORLD'`, animated `follow_transform`, `inherit_motion`; ray-parity containment).\n"
        "- Couple directly with Exact IPC Cloth (`deformable_physics_sim` / `multiphysics_coupled_sim`) or Cosserat Hair "
        "(`hair_dynamics_sim(operation='BAKE_COSSERAT', airflow={...})`): conservative post-clamp equal-and-opposite momentum exchange "
        "with double-precision residual carry-over (relative imbalance < 1e-4) followed by incremental Helmholtz-Hodge divergence projection, "
        "with zero double-drag. Unsupported XPBD/rigid/strand/tearing+airflow combinations refuse explicitly. Visualize via "
        "`multiphysics_coupled_sim(operation='BAKE_FLOW_VIEW', airflow={flow_view_mode:'STREAMLINES'|'TRACERS'|'CELLS'|'SLICE_SPEED'|'SLICE_PRESSURE'|'SLICE_ARROWS'})`.\n"
        "- Declarative AST physics recipes (`airflow.recipes`): bounded DAG (`CONSTANT`, `FRAME`, `ATTRIBUTE`, `CURVE`, `ADD`, `MULTIPLY`, `CLAMP`, `REMAP`, `MIX`, `SMOOTHSTEP`) "
        "driving `wind_speed`, `wind_vec`, `air_density`, `vorticity`, or `nozzle_strength` — zero `eval`, cycle-checked, SHA-256 digested.\n\n"
        "## 2. Garment Studio Tailor Mode Craft & Non-Destructive Finished View\n"
        "- Auto-match seams + ease bands (read-only): `garment_pattern_graph(operation='SUGGEST_SEAMS', garment_object=...)` -> GREEN/AMBER/RED ease %.\n"
        "- Multi-ply seam allowances & signed folds (internal & cross-seam): `garment_pattern_graph` seam fields `allowance_mode='NONE'|'PRESSED_OPEN'|'TO_ONE_SIDE'|'FELLED'`, `allowance_width_mm`, `allowance_side='BOTH'|'A'|'B'`, `seam_fold_deg` (preserves explicit `0.0°`), `fold_direction`.\n"
        "- Layered dressing (immutable flat rest): `deformable_physics_sim(operation='START_FROM_FRAME'|'BACK_TO_FIRST_START'|'CHECK_FIT_SLIDE'|'HOLD_WAIST')`.\n"
        "- Elastic topstitching & rigid trim tacks: `garment_procedural_shell(operation='TOPSTITCH_ADD'|'TRIM_TACK_ADD')` (with optional `tack_barycentric`).\n"
        "- Non-destructive Blender 5.3 Finished View: `garment_procedural_shell(operation='FINISHED_VIEW_BUILD'|'FINISHED_VIEW_REMOVE'|'FINISHED_VIEW_INSPECT')` "
        "using native `GeometryNodeMergePoints` welding ONLY authorized closed seam pairs with live per-vertex tolerance (never joining excluded button/zipper/placket/gather endpoints or >closure_tol_m pairs, even transitively) while keeping overlapping panels separate, plus Subsurf, seam grooves/stitch dents, and Solidify thickness/plies/lining.\n\n"
        "## 3. Multi-Pass Adaptive Exact IPC Cloth Refinement\n"
        "- Inline multi-pass: `deformable_physics_sim(operation='SIMULATE_TIMELINE', solver_mode='IPC_EXACT', refine_passes=2, refine_max_increase=2.0)`.\n"
        "- Standalone refine & exact restore: `deformable_physics_sim(operation='REFINE_SHELLS'|'RESTORE_COARSE_MESH')`.\n"
        "- Conforming red-green subdivision (0 T-junctions, preserved indices `0..N-1`), IPC minimum edge-length guard `>= 2.3*(thickness + contact_gap)` checked on ALL newly created edges and diagonals across start & rest meshes plus exact cloth/collider clearance & float32 quantization certification, preflight-validated lossless attribute/UV/pin/seam/trim/shape-key transfer (with automatic Finished View suspend/rebuild), mandatory pass certification, and tamper-checked reversible compressed coarse backup.\n\n"
        "## 4. Unified Simulation Pipeline Graph IR & Native `AngeloSimNodeTree`\n"
        "- Bidirectional native Blender 5.3 `AngeloSimNodeTree` (16 typed nodes: Garment/Body/Hair/Seam/Allowance/Topstitch/TrimTack/WaistHold/Nozzle/FieldExpr/AirDomain/CoupledIPC/AdaptiveRefine/FinishedView/FlowView/QualityCheck) synced 1:1 with Studio Cards and `scene['angelo_sim_pipeline_v1']` (never auto-bakes on node edits).\n"
        "- Agent read-only ops on `multiphysics_coupled_sim`: `INSPECT_PIPELINE`, `VALIDATE_PIPELINE` (cycles, socket types, Finished View downstream invariant), `PLAN_SIMULATION` (dry-run voxel/RAM/tri/dirty-node estimate), `INSPECT_RESULT`, `COMPARE_RESULTS`.\n"
        "- Agent mutating ops: `PATCH_PIPELINE` (atomic revision-checked patch + optional `sync_node_tree=true`), `RESTORE_RESULT` (restore recorded solve snapshot), `CLEAR_FLOW_VIEW`.\n"
    )


def guide_visual_diagnostics() -> str:
    """Concise single-topic guide for Native Visual Diagnostics on angelo_view."""
    return (
        "# Native Visual Diagnostics (`angelo_view`, Zero OpenCV, Cross-Platform)\n\n"
        "Use `angelo_view` natively across macOS, Windows, and Linux for pixel-level visual QA instead of installing "
        "OpenCV or capturing repetitive single-angle screenshots.\n\n"
        "## 1. One-Image Multi-Angle Turnaround Contact Sheets (`sheet=true`)\n"
        "- Pack **2–12 views** (including full 8-angle eye-level 360° turnarounds or 12-panel 4×3 QA boards) into one "
        "aspect-preserving labeled PNG (counts as **1 vision slot** in the conversation budget).\n"
        "- Eye-level turnaround angles (`FRONT`, `FRONT_RIGHT`, `RIGHT`, `BACK_RIGHT`, `BACK`, `BACK_LEFT`, `LEFT`, "
        "`FRONT_LEFT`) automatically share a uniform orthographic scale so features align horizontally across tiles.\n"
        "- Example: `angelo_view(views=['FRONT','FRONT_RIGHT','RIGHT','BACK'], shading='MATCAP', sheet=true)`.\n\n"
        "## 2. Pure B&W Geometric Silhouette Mask (`shading='SILHOUETTE'`)\n"
        "- Host-drawn pure black/white mask (`0`/`255`, zero lighting/material interference, zero scene writes, "
        "nearest-neighbor mask packing).\n"
        "- Isolated to `targets` when given; returns `silhouette` telemetry (`area_px`, `foreground_share`, "
        "`bbox_px`, `centroid_px`, `touches_border`). Comparing two `SILHOUETTE` captures with `against` returns "
        "directional white/cyan/red overlap plus `silhouette_diff` (`iou`, `added_px`, `removed_px`, `centroid_shift_px`).\n\n"
        "## 3. Read-Only Target / Part Isolation (`isolate=true`)\n"
        "- Pass `targets=[...]` + `isolate=true` to inspect parts without occluding neighbors.\n"
        "- Temporarily hides non-target drawable objects while keeping lights, probes, and cameras intact (indirect "
        "occlusion/emission from hidden meshes omitted); restores & verifies visibility, selection, and active object "
        "(refused if any hidden candidate is in Edit/Sculpt mode; Armatures in Pose Mode stay unaffected).\n\n"
        "## 4. Before/After Diff Heatmaps (`against`) & Reference Heatmaps (`compare='HEATMAP'`)\n"
        "- Pass `against='<prior view_id>'` (default `STRIP`: `[BEFORE | AFTER | DIFF]`) or "
        "`against={'view_id': '<id>', 'mode': 'HEATMAP'|'PAIR'|'STRIP'}`.\n"
        "- Uses a bounded lossless raw-baseline cache (`view_cache.baselines`) so multi-turn chaining (`v1 -> v2 -> v3`) "
        "and headless/worker/server sessions compare clean pre-composite scene pixels with inline Turbo legends.\n"
        "- Matches sheet tiles by view identity (supporting subsets & reordered angles), auto-locks each matched camera, "
        "and refuses incompatible layouts cleanly.\n"
        "- Reports `against.camera_matched`, `diff` (`changed_pixels`, `changed_pct`, `mean_abs_diff`, `p95_abs_diff`, "
        "`max_abs_diff`, `changed_region`), and deterministic non-overlapping `#1–#3` `hotspots` with `bbox_px`, `peak_delta`, and `crop_hint`.\n"
        "- For reference comparison, pass `views=[{axis: 'FRONT', reference: '<ref_id>', compare: 'HEATMAP'|'OUTLINE'|'OVERLAY'|'PAIR'}]` "
        "(or a free camera); transparent references are alpha-masked automatically.\n\n"
        "## 5. Auto-Hotspot Defect Magnification (`crop='HOTSPOT'`)\n"
        "- Pass `crop='HOTSPOT'`, `'HOTSPOT:1'`..`'HOTSPOT:3'`, or `{'hotspot': 1, 'pad': 0.1}` alongside `against`, "
        "`compare='HEATMAP'`, `compare='PAIR'`, or `compare='OUTLINE'` to auto-crop and upscale the highest-deviation "
        "region with crisp post-upscale corner brackets (`[BEFORE | AFTER | DIFF]` or `[REF | VIEW]` on single views, "
        "square magnified heatmap tiles on sheets).\n"
    )
