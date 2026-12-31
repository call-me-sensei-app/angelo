# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure identifier mapping from Angelo-native action kinds to Angelo UI menu/card paths (no bpy, no UI strings).

Every entry holds symbolic keys only; ``learn_routes`` maps each key to its ``n_`` constant so all human-visible text
stays inside ``UI_MODULES`` and is scanned and extracted by ``scripts/angelo/i18n/cli.py``.
"""

from . import learn_routes_v300 as _lr300

# Exact Angelo-native action kinds in ``ACTION_SCHEMAS``:
#   kind -> (title_key, path_keys, mode, param_fields, note_key)
ANGELO_EXACT = {
    # Stylized Hair Toolkit
    "stylized_hair_panel": (
        "hair_panel", ("plus", "model", "stylized_hair"), "OBJECT",
        ("operation", "preset", "side", "island", "clearance_mm", "width", "length", "arch",
         "panel_object", "points_uv", "delta", "subassembly_preset", "proxy_shape"), "hair_card",
    ),
    "stylized_hair_wall": (
        "hair_wall", ("plus", "model", "stylized_hair"), "OBJECT",
        ("profile", "extrude_thickness", "clearance_mm", "samples_v", "unpose_to_rest"), "hair_wall_keys",
    ),
    "stylized_hair_braid": (
        "hair_braid", ("plus", "model", "stylized_hair"), "OBJECT",
        ("link_count", "strands", "profile", "width", "thickness", "twist_deg", "clearance_mm"), "hair_braid_keys",
    ),
    "stylized_hair_highlight": (
        "hair_highlight", ("plus", "model", "stylized_hair"), "OBJECT",
        ("preset", "hair_color", "highlight_strength", "band_height", "comb_breakup"), "hair_card",
    ),
    "stylized_hair_spec": (
        "hair_spec", ("plus", "model", "stylized_hair"), "OBJECT",
        ("head_object", "camera_views", "construction_method", "persist_datablock"), "hair_spec_card",
    ),
    # Character Conform
    "character_conform": (
        "char_conform", ("plus", "model", "char_conform"), "OBJECT",
        ("operation", "mode", "region", "projection_mode", "lock_regions", "symmetry_x", "rig_fit", "transfer_shape_keys"),
        "char_conform_card",
    ),
    # Rig & Skinning Transfer
    "rig_transfer": (
        "rig_transfer", ("plus", "rig", "rig_transfer"), "OBJECT",
        ("operation", "use_studio_donor", "transfer_helpers", "transfer_shape_keys", "include_fingers", "symmetry_x"),
        "rig_transfer_card",
    ),
    # Character Precision Pack
    "mesh_set_flow": (
        "mesh_set_flow", ("plus", "model", "char_precision"), "OBJECT",
        ("strength", "iterations", "preserve_boundaries", "respect_symmetry"), "char_precision_card",
    ),
    "mesh_smart_extrude": (
        "mesh_smart_extrude", ("plus", "model", "char_precision"), "OBJECT",
        ("distance", "direction", "merge_threshold_mm", "dissolve_coplanar"), "char_precision_card",
    ),
    "pose_rbf_corrective": (
        "pose_rbf", ("plus", "model", "char_precision"), "OBJECT",
        ("bone_name", "shape_key_name", "kernel", "radius_deg", "mirror_x"), "char_precision_card",
    ),
    "ref_board_audit": (
        "ref_board_audit", ("plus", "model", "char_precision"), "OBJECT",
        ("views", "resolution", "iou_min", "p95_mm_max", "tri_budget", "install_overlay"), "char_precision_card",
    ),
    # Takes & Render Overrides + Blockout Video Guides
    "scene_take_manage": (
        "scene_take", ("plus", "create", "render", "takes"), "OBJECT",
        ("operation", "take_name", "camera", "world_strength", "color_preset", "hidden_collections",
         "override_material", "frame_start", "frame_end", "render_engine", "samples", "marked"),
        "takes_card",
    ),
    "blockout_video_render": (
        "blockout_video_render", ("plus", "create", "render", "blockout_video"), "OBJECT",
        ("preset", "passes", "camera_move", "engine", "color_id_mode", "width", "height", "fps",
         "invert_depth", "edge_threshold", "edge_invert", "export_mp4", "output_dir", "dry_run"),
        "blockout_video_card",
    ),
    # Layered Non-Destructive 3D PBR Texture Painting
    "pbr_paint_layer": (
        "pbr_paint_layer", ("plus", "model", "pbr_paint"), "OBJECT",
        ("operation", "layer_name", "layer_type", "smart_preset", "resolution",
         "blend_mode", "opacity", "visible", "mask_source", "mask_threshold", "mask_invert"),
        "pbr_paint_card",
    ),
    # OpenPBR, MaterialX .mtlx I/O & Parallax Occlusion Mapping
    "openpbr_material": (
        "openpbr_material", ("plus", "create", "render", "openpbr_fx"), "OBJECT",
        ("operation", "material_name", "preset", "base_weight", "base_color", "base_metalness",
         "specular_roughness", "coat_weight", "thin_film_thickness", "render_swatch"),
        "openpbr_card",
    ),
    "materialx_io": (
        "materialx_io", ("plus", "create", "render", "openpbr_fx"), "OBJECT",
        ("operation", "filepath", "material_name", "target_object", "assign_to_target"),
        "openpbr_card",
    ),
    "parallax_occlusion_map": (
        "parallax_occlusion_map", ("plus", "create", "render", "openpbr_fx"), "OBJECT",
        ("operation", "material_name", "height_image", "depth_scale", "steps", "self_shadow"),
        "openpbr_card",
    ),
    # Universal Fields & Motion Graphics Toolset
    "mograph_field_stack": (
        "mograph_field_stack", ("plus", "model", "mograph_fields"), "OBJECT",
        ("operation", "fields", "attribute_name", "vertex_group", "frame"),
        "mograph_fields_card",
    ),
    "mograph_cloner_effector": (
        "mograph_cloner_effector", ("plus", "model", "mograph_fields"), "OBJECT",
        ("mode", "count_x", "count_y", "count_z", "spacing", "effector", "field_radius"),
        "mograph_fields_card",
    ),
    "voronoi_fracture": (
        "voronoi_fracture", ("plus", "model", "mograph_fields"), "OBJECT",
        ("cell_count", "seed", "distribution", "explode_gap", "separate_shards"),
        "mograph_fields_card",
    ),
    "mograph_tracer": (
        "mograph_tracer", ("plus", "model", "mograph_fields"), "OBJECT",
        ("target_objects", "mode", "frame_start", "frame_end", "step", "bevel_depth"),
        "mograph_fields_card",
    ),
    "motion_text_3d": (
        "motion_text_3d", ("plus", "model", "mograph_fields"), "OBJECT",
        ("text", "font_size", "extrude_depth", "character_spacing", "effector_offset_z"),
        "mograph_fields_card",
    ),
    # Transformable Groups, Live Primitives, Instanced Modifiers, Multi-Edit & Pro Splines
    "scene_group_object": (
        "scene_group_object", ("plus", "model", "pro_scene"), "OBJECT",
        ("operation", "group_name", "member_objects", "center_pivot", "modifier_type"),
        "pro_scene_card",
    ),
    "live_primitive_update": (
        "live_primitive_update", ("plus", "model", "pro_scene"), "OBJECT",
        ("primitive_type", "size", "radius", "minor_radius", "depth", "segments", "teeth", "steps"),
        "pro_scene_card",
    ),
    "instanced_modifier_sync": (
        "instanced_modifier_sync", ("plus", "model", "pro_scene"), "OBJECT",
        ("operation", "source_object", "target_objects", "modifier_name"),
        "pro_scene_card",
    ),
    "multi_object_property_edit": (
        "multi_object_property_edit", ("plus", "model", "pro_scene"), "OBJECT",
        ("target_objects", "property_name", "mode", "vector_value", "scalar_value", "bool_value"),
        "pro_scene_card",
    ),
    "spline_pro_ops": (
        "spline_pro_ops", ("plus", "model", "pro_scene"), "OBJECT",
        ("operation", "offset_distance", "fillet_radius", "trim_start", "resample_count", "boolean_op"),
        "pro_scene_card",
    ),
    "cad_bim_remodel_ops": (
        "cad_bim_remodel", ("plus", "model", "arch_cad"), "OBJECT",
        ("operation", "source_path", "revision_id", "role", "tile_size_m", "dry_run"),
        "arch_cad_card",
    ),
    "subd_cage_ops": (
        "subd_cage", ("plus", "model", "pro_scene"), "OBJECT",
        ("operation", "target_object", "target_faces", "edge_support", "holding_offset_m", "viewport_levels", "render_levels", "dry_run"),
        "pro_scene_card",
    ),
    # Geodesic Voxel Skin Binding, Weight Layers & Cached Playback
    "skin_voxel_bind": (
        "skin_voxel_bind", ("plus", "rig", "skin_voxel"), "OBJECT",
        ("armature", "voxel_resolution", "falloff", "max_influences", "bind_mode"), "skin_voxel_card",
    ),
    "skin_weight_layer": (
        "skin_weight_layer", ("plus", "rig", "skin_voxel"), "OBJECT",
        ("operation", "layer_name", "mix_mode", "influence", "muted", "solo", "bone_name", "weight_value"), "skin_voxel_card",
    ),
    "playback_cache_manage": (
        "playback_cache_manage", ("plus", "rig", "skin_voxel"), "OBJECT",
        ("operation", "frame_start", "frame_end", "step", "cache_physics"), "skin_voxel_card",
    ),
    # Light Mixer & Gobos/IES
    "light_mixer_adjust": (
        "light_mixer_adjust", ("plus", "create", "render", "light_mixer"), "OBJECT",
        ("operation", "group_name", "ev", "tint", "muted", "solo", "assign_all_lights"), "light_mixer_card",
    ),
    "light_gobo_ies": (
        "light_gobo_ies", ("plus", "create", "render", "light_mixer"), "OBJECT",
        ("pattern", "scale", "contrast", "rotation_deg", "softness", "ies_falloff", "enable"), "light_mixer_card",
    ),
    # Animator Tactile Pack
    "anim_space_switch": (
        "anim_space_switch", ("plus", "rig", "animator_pack"), "OBJECT",
        ("bone_name", "space_type", "parent_bone", "frame_start", "frame_end", "mask_preset"), "animator_pack_card",
    ),
    "anim_rig_picker_build": (
        "anim_rig_picker", ("plus", "rig", "animator_pack"), "OBJECT",
        ("include_deform_only", "mask_preset", "ghost_mode"), "animator_pack_card",
    ),
    "anim_leg_antipop": (
        "anim_leg_antipop", ("plus", "rig", "animator_pack"), "OBJECT",
        ("operation", "frame_start", "frame_end", "legs", "soft_ratio", "max_ratio", "solve_mode", "contact_mode"), "animator_pack_card",
    ),
    "anim_sliders": (
        "anim_sliders", ("plus", "rig", "animator_pack"), "OBJECT",
        ("mode", "factor", "frame_start", "frame_end", "include_shape_keys", "overshoot"), "animator_pack_card",
    ),
    "anim_motion_tools": (
        "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT",
        ("operation", "bone_name", "frame_start", "frame_end", "offset_space", "mirror_mode", "set_name"), "animator_pack_card",
    ),
    "motion_ref_deck_ops": (
        "motion_ref_deck_ops", ("plus", "rig", "animator_pack"), "OBJECT",
        ("operation", "board_action", "grid_mode", "filepath", "clip_id", "sync_mode", "timing_mode", "loop_mode", "flip_h", "tool"),
        "animator_pack_card",
    ),
    "tactile_hand_feel": (
        "tactile_hand_feel", ("plus", "rig", "animator_pack"), "OBJECT",
        ("mode", "side", "auto_sense_radius_m", "clearance_mm", "thumb_opposition"), "animator_pack_card",
    ),
    "puppet_body_pose": (
        "puppet_body_pose", ("plus", "rig", "animator_pack"), "OBJECT",
        ("operation", "foot_contact_mode", "floor_collision", "avoid_body_collision", "tween_mode", "tween_factor"), "animator_pack_card",
    ),
    # Volume Builder SDF, Parametric Array & Real-World Metric UV
    "volume_sdf_build": (
        "volume_sdf", ("plus", "model", "volume_array"), "OBJECT",
        ("operation", "voxel_size", "smooth_iters", "dilate_mm"), "volume_array_card",
    ),
    "parametric_array_build": (
        "parametric_array", ("plus", "model", "volume_array"), "OBJECT",
        ("mode", "count", "spacing", "radius", "align_to_tangent", "jitter_scale", "jitter_rot_deg", "seed"), "volume_array_card",
    ),
    "uv_real_world_scale": (
        "uv_real_world", ("plus", "model", "volume_array"), "OBJECT",
        ("tile_size_m", "uv_map", "per_island"), "volume_array_card",
    ),
    # Garment Studio
    "garment_pattern_create": (
        "garment_pattern", ("plus", "model", "garment_studio"), "OBJECT",
        ("block", "fabric_preset", "layer_order", "ease_mm", "hem_offset_mm", "pleat_count", "quad_density_cm", "open_front"), "garment_studio_card",
    ),
    "garment_sew_drape": (
        "garment_drape", ("plus", "model", "garment_studio"), "OBJECT",
        ("garments", "fabric_preset", "layer_order", "layer_gap_mm", "sim_steps", "seam_stiffness", "variant_seed", "tag_spring_chains"), "garment_studio_card",
    ),
    "garment_quad_finalize": (
        "garment_quad", ("plus", "model", "garment_studio"), "OBJECT",
        ("clean_fold_strength", "clean_fold_iters", "weld_seams", "metric_uvs", "proxy_normal_blend", "recompute_seam_ao"), "garment_studio_card",
    ),
    "garment_trim_shade": (
        "garment_trim", ("plus", "model", "garment_studio"), "OBJECT",
        ("fabric_preset", "base_color", "rolled_hem_mm", "seam_piping_mm", "add_collar", "add_hardware", "outline_mm"), "garment_studio_card",
    ),
    "garment_stylized_folds": (
        "garment_folds", ("plus", "model", "garment_studio"), "OBJECT",
        ("mode", "strokes", "mirror_x", "peak_offset_mm", "valley_offset_mm", "bevel_width_mm", "crease_angle_deg", "bake_game_normals"), "garment_studio_card",
    ),
    "garment_pattern_tools": (
        "garment_pattern_tools", ("plus", "model", "garment_studio"), "OBJECT",
        ("operation", "guide_region", "dart_width_mm", "spread_mode", "spread_mm", "offset_mm", "elastic_shrink", "strengthen_factor", "piece_state"), "garment_studio_card",
    ),
    "garment_flat_retopo": (
        "garment_flat_retopo", ("plus", "model", "garment_studio"), "OBJECT",
        ("operation", "spacing_mm", "crease_angle_deg", "weld_mm"), "garment_studio_card",
    ),
    "garment_procedural_shell": (
        "garment_procedural_shell", ("plus", "model", "garment_studio"), "OBJECT",
        ("operation", "zones", "opening", "zipper_open", "threshold", "pocket_side", "occlusion_mode"), "garment_studio_card",
    ),
    "deformable_physics_sim": (
        "deformable_physics_sim", ("plus", "model", "garment_studio"), "OBJECT",
        ("operation", "role", "fabric_preset", "soft_body_preset", "frames", "enable_dat", "enable_plasticity", "enable_tearing", "bake_mode"), "garment_studio_card",
    ),
    "wrinkle_tension_maps": (
        "wrinkle_maps", ("plus", "model", "garment_studio"), "OBJECT",
        ("operation", "target_mode", "resolution", "tension_sensitivity", "compress_normal_strength", "stretch_normal_strength", "wrinkle_ao_strength"), "garment_studio_card",
    ),
    # Clothing Refit
    "cloth_refit_avatar": (
        "cloth_refit", ("plus", "rig", "cloth_refit"), "OBJECT",
        ("align_mode", "clearance_mm", "ease_mm", "fabric_preset", "transfer_weights", "max_bone_influences", "store_as_shape_key"),
        "cloth_refit_card",
    ),
    "cloth_refit_multilayer": (
        "cloth_refit", ("plus", "rig", "cloth_refit"), "OBJECT",
        ("garments", "layer_orders", "fabric_presets", "layer_gap_mm", "variant_seed", "tag_spring_chains"),
        "cloth_refit_card",
    ),
    "cloth_refit_clipping_fix": (
        "cloth_clipping", ("plus", "rig", "cloth_refit"), "OBJECT",
        ("fix_mode", "pose_profile", "clearance_mm", "create_corrective_keys", "mask_covered_body"),
        "cloth_refit_card",
    ),
    "cloth_refit_export_toggle": (
        "cloth_export", ("plus", "rig", "cloth_refit"), "OBJECT",
        ("export_mode", "shape_key_name", "toggle_property", "mask_covered_body"),
        "cloth_refit_card",
    ),
    # Anime & Stylized Toolkit + v2.4.0 Anime Character
    "anime_cel_shader": (
        "anime_cel", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("style", "bands", "base_color", "shadow_color", "shadow_threshold", "rim_strength"), "anime_card",
    ),
    "anime_outline": (
        "anime_outline", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("thickness", "color", "vertex_group", "thickness_factor"), "anime_card",
    ),
    "anime_face_normals": (
        "anime_normals", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("vertex_group", "mix_factor", "apply"), "anime_card",
    ),
    "anime_lineart": (
        "anime_lineart", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("source_type", "thickness", "color", "crease_threshold"), "anime_card",
    ),
    "anime_hair_strand": (
        "anime_hair_strand", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("profile", "length", "width", "thickness", "segments"), "anime_card",
    ),
    "anime_lighting": (
        "anime_lighting", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("key_energy", "fill_energy", "rim_energy", "view_transform"), "anime_card",
    ),
    "anime_character_base": (
        "anime_char_base", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("style", "body_type", "part", "pose", "height_m", "subdiv_levels"), "anime_card",
    ),
    "anime_eye_kit": (
        "anime_eye_kit", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("eye_shape", "highlight_style", "iris_color", "eye_scale", "include_mouth_interior"), "anime_card",
    ),
    "anime_hair_style": (
        "anime_hair_style", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("bangs", "back_style", "side_locks", "length", "strand_count", "clearance_mm", "hair_color", "ahoge"), "anime_card",
    ),
    "anime_face_sdf_shader": (
        "anime_face_sdf", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("skin_color", "shadow_color", "blush_strength", "light_azimuth_deg", "sdf_resolution"), "anime_card",
    ),
    "anime_garment_fit": (
        "anime_garment_fit", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("garment_preset", "clearance_mm", "hem_length", "transfer_weights", "mask_covered_body"), "anime_card",
    ),
    "anime_character_check": (
        "anime_char_check", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("eyes", "hair", "garments"), "anime_card",
    ),
    "puppet_25d_ops": (
        "puppet_25d", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("operation", "preset", "shading_mode", "camera_coupling", "style", "strength"), "anime_card",
    ),
    "rig_anim_studio_ops": (
        "rig_anim_studio", ("plus", "rig", "animator_pack"), "OBJECT",
        ("operation", "preset", "layer_name", "deformer_kind", "engine", "subdiv_level"), "animator_pack_card",
    ),
    "painterly_studio_ops": (
        "painterly_studio", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("operation", "style", "passes", "lighting_mode", "time_of_day", "paper"), "anime_card",
    ),
    "gsplat_rig_ops": (
        "gsplat_rig", ("plus", "inspect", "game_dev"), "OBJECT",
        ("operation", "target_splats", "sampling_mode", "silhouette_sharpness", "deform_scale_mode", "export_format"), "game_dev_card",
    ),
    "weathering_ops": (
        "weathering", ("plus", "model", "pbr_paint"), "OBJECT",
        ("operation", "preset", "ground_object", "contact_objects", "mask_detail", "strength", "dent_depth_m", "erosion"), "pbr_paint_weathering_card",
    ),
    "cornea_eye_ops": (
        "cornea_eye", ("plus", "model", "char_studio"), "OBJECT",
        ("operation", "preset", "pupil_dilation", "ior", "caustic_strength", "eyeshine_strength", "targets"), "char_studio_card",
    ),
    "twist_corrective_ops": (
        "twist_corrective", ("plus", "rig", "skin_voxel"), "OBJECT",
        ("operation", "limbs", "twist_count", "twist_mode", "basis", "presets", "strength", "max_influences"), "skin_voxel_card",
    ),
    "painterly_foliage_ops": (
        "painterly_foliage", ("plus", "create", "render", "anime_toolkit"), "OBJECT",
        ("operation", "preset", "brush_style", "palette", "card_density", "card_mode", "export_format"), "anime_card",
    ),
    "body_jiggle_ops": (
        "body_jiggle", ("plus", "rig", "animator_pack"), "OBJECT",
        ("operation", "mode", "preset", "support", "amount", "export_target", "export_mode"), "animator_pack_card",
    ),
    "blend_compact_ops": (
        "blend_compact", ("plus", "create", "render", "takes"), "OBJECT",
        ("operation", "preset", "image_codec", "bundle_mode", "unpack_mode", "output_path"), "takes_card",
    ),
    "treegen_studio": (
        "treegen_studio", ("plus", "model", "foliage_studio"), "OBJECT",
        ("operation", "species", "kind", "height", "habit", "detail", "resolution", "autumn", "shader_mode", "ground_preset"),
        "foliage_studio_sidebar",
    ),
    "crowd_studio_ops": (
        "crowd_studio", ("plus", "model", "pro_scene"), "OBJECT",
        ("operation", "formation", "count", "clip", "palette", "teams"), "pro_scene_card",
    ),
    # Hand Grab
    "hand_grab_prop": (
        "hand_grab", ("plus", "rig", "hand_grab"), "OBJECT",
        ("side", "hand", "mode", "grip_style", "clearance", "keyframe"), "hand_grab_card",
    ),
    # Shape Key Toolkit
    "shape_key_sync": (
        "sk_sync", ("plus", "rig", "shape_keys"), "OBJECT",
        ("action", "match_mode", "categories", "overwrite_drivers"), "shape_key_card",
    ),
    "shape_key_cleanup": (
        "sk_cleanup", ("plus", "rig", "shape_keys"), "OBJECT",
        ("remove_empty", "remove_duplicates", "remove_broken_drivers", "reset_values"), "shape_key_card",
    ),
    "shape_key_batch": (
        "sk_batch", ("plus", "rig", "shape_keys"), "OBJECT",
        ("mode", "values", "categories", "frame"), "shape_key_card",
    ),
    # W-12 Animation Layers
    "anim_layer": (
        "anim_layers", ("plus", "rig", "anim_layers"), "OBJECT",
        ("operation", "layer", "name", "mix_mode", "influence", "mute", "solo", "to_index", "frame_range"),
        "anim_layers_panel",
    ),
}

# Wrapped Angelo operator kinds (registered in ``wrapped_op_modules.AGENT_KINDS``):
#   kind -> (path_keys, param_fields)
WRAPPED_ANGELO_UI = {
    "body_pose": (("plus", "rig", "pose_body"),
                  ("targets", "right_hand", "left_hand", "head", "hips", "left_foot", "right_foot")),
    "rig_retarget": (("plus", "rig", "rig_retarget"), ("source", "root_motion", "limbs", "limits")),
    "root_motion_extract": (("plus", "rig", "root_motion"), ("mode", "yaw")),
}

# Prefix-based Angelo-native UI mapping for Angelo tools invoked via non-catalog / future action kinds:
#   (prefix, title_key, path_keys, mode, note_key)
ANGELO_PREFIXES = (
    ("stylized_hair_", "stylized_hair", ("plus", "model", "stylized_hair"), "OBJECT", "hair_card"),
    ("garment_", "garment_studio", ("plus", "model", "garment_studio"), "OBJECT", "garment_studio_card"),
    ("char_conform", "char_conform", ("plus", "model", "char_conform"), "OBJECT", "char_conform_card"),
    ("rig_transfer", "rig_transfer", ("plus", "rig", "rig_transfer"), "OBJECT", "rig_transfer_card"),
    ("pose_rbf_", "pose_rbf", ("plus", "model", "char_precision"), "OBJECT", "char_precision_card"),
    ("ref_board_", "ref_board_audit", ("plus", "model", "char_precision"), "OBJECT", "char_precision_card"),
    ("scene_take_", "takes", ("plus", "create", "render", "takes"), "OBJECT", "takes_card"),
    ("blockout_video_", "blockout_video", ("plus", "create", "render", "blockout_video"), "OBJECT", "blockout_video_card"),
    ("pbr_paint_", "pbr_paint", ("plus", "model", "pbr_paint"), "OBJECT", "pbr_paint_card"),
    ("openpbr_", "openpbr_fx", ("plus", "create", "render", "openpbr_fx"), "OBJECT", "openpbr_card"),
    ("materialx_", "materialx_io", ("plus", "create", "render", "openpbr_fx"), "OBJECT", "openpbr_card"),
    ("parallax_occlusion_", "parallax_occlusion_map", ("plus", "create", "render", "openpbr_fx"), "OBJECT", "openpbr_card"),
    ("mograph_", "mograph_fields", ("plus", "model", "mograph_fields"), "OBJECT", "mograph_fields_card"),
    ("voronoi_", "voronoi_fracture", ("plus", "model", "mograph_fields"), "OBJECT", "mograph_fields_card"),
    ("motion_text_", "motion_text_3d", ("plus", "model", "mograph_fields"), "OBJECT", "mograph_fields_card"),
    ("scene_group_", "scene_group_object", ("plus", "model", "pro_scene"), "OBJECT", "pro_scene_card"),
    ("live_primitive_", "live_primitive_update", ("plus", "model", "pro_scene"), "OBJECT", "pro_scene_card"),
    ("instanced_modifier_", "instanced_modifier_sync", ("plus", "model", "pro_scene"), "OBJECT", "pro_scene_card"),
    ("multi_object_", "multi_object_property_edit", ("plus", "model", "pro_scene"), "OBJECT", "pro_scene_card"),
    ("spline_pro_", "spline_pro_ops", ("plus", "model", "pro_scene"), "OBJECT", "pro_scene_card"),
    ("skin_voxel_", "skin_voxel", ("plus", "rig", "skin_voxel"), "OBJECT", "skin_voxel_card"),
    ("skin_weight_", "skin_weight_layer", ("plus", "rig", "skin_voxel"), "OBJECT", "skin_voxel_card"),
    ("playback_cache_", "playback_cache_manage", ("plus", "rig", "skin_voxel"), "OBJECT", "skin_voxel_card"),
    ("light_mixer_", "light_mixer", ("plus", "create", "render", "light_mixer"), "OBJECT", "light_mixer_card"),
    ("light_gobo_", "light_gobo_ies", ("plus", "create", "render", "light_mixer"), "OBJECT", "light_mixer_card"),
    ("anim_space_", "anim_space_switch", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_leg_antipop", "anim_leg_antipop", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_rig_picker", "anim_rig_picker", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_slider", "anim_sliders", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_temp_pivot", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_xform", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_global_offset", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_repath", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_apply_ease", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_even_speed", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_face_travel", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_motion_trail", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_ghost_overlay", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_mirror_anim", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("anim_selection_set", "anim_motion_tools", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("volume_sdf_", "volume_sdf", ("plus", "model", "volume_array"), "OBJECT", "volume_array_card"),
    ("parametric_array_", "parametric_array", ("plus", "model", "volume_array"), "OBJECT", "volume_array_card"),
    ("uv_real_world_", "uv_real_world", ("plus", "model", "volume_array"), "OBJECT", "volume_array_card"),
    ("cloth_refit_", "cloth_refit", ("plus", "rig", "cloth_refit"), "OBJECT", "cloth_refit_card"),
    ("anime_character", "anime_char_base", ("plus", "create", "render", "anime_toolkit"), "OBJECT", "anime_card"),
    ("anime_", "anime_toolkit", ("plus", "create", "render", "anime_toolkit"), "OBJECT", "anime_card"),
    ("flesh_", "flesh", ("plus", "rig", "flesh"), "OBJECT", "flesh_card"),
    ("hand_grab", "hand_grab", ("plus", "rig", "hand_grab"), "OBJECT", "hand_grab_card"),
    ("face_rig", "face_expressions", ("plus", "rig", "face_expressions"), "OBJECT", "angelo_card"),
    ("face_expressions", "face_expressions", ("plus", "rig", "face_expressions"), "OBJECT", "angelo_card"),
    ("rig_auto", "rig_auto", ("plus", "rig", "rig_auto"), "OBJECT", "angelo_card"),
    ("rig_twist", "rig_twist", ("plus", "rig", "rig_twist"), "OBJECT", "angelo_card"),
    ("decal_", "decals", ("plus", "model", "decals"), "OBJECT", "angelo_card"),
    ("scatter_", "scatter", ("plus", "create", "scatter"), "OBJECT", "angelo_card"),
    ("pixel_art", "pixel_art", ("plus", "model", "pixel_art"), "OBJECT", "angelo_card"),
    ("bevel_edit", "bevel_edit", ("plus", "model", "bevel_edit"), "OBJECT", "angelo_card"),
    ("light_place", "light_place", ("plus", "create", "render", "light_place"), "OBJECT", "angelo_card"),
    ("sky_", "sky", ("plus", "create", "render", "sky"), "OBJECT", "angelo_card"),
    ("bake_maps", "bake_maps", ("plus", "create", "render", "bake_maps"), "OBJECT", "angelo_card"),
    ("shape_key", "shape_keys", ("plus", "rig", "shape_keys"), "OBJECT", "shape_key_card"),
    ("anim_layer", "anim_layers", ("plus", "rig", "anim_layers"), "OBJECT", "anim_layers_panel"),
    ("motion_ref_deck", "motion_ref_deck_ops", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("motion_", "ai_motion", ("plus", "rig", "ai_motion"), "OBJECT", "angelo_card"),
) + _lr300.V300_ANGELO_PREFIXES

ANGELO_EXACT.update(_lr300.V300_ANGELO_ROUTES)


def exact_spec(kind):
    return ANGELO_EXACT.get(kind)


def wrapped_spec(kind):
    return WRAPPED_ANGELO_UI.get(kind)


def prefix_spec(kind):
    if not isinstance(kind, str) or not kind:
        return None
    for prefix, title_key, path_keys, mode, note_key in ANGELO_PREFIXES:
        if kind.startswith(prefix):
            return (title_key, path_keys, mode, (), note_key)
    return None


_OP_PARAM_FIELDS = {
    ("jewelry_setting_build", "SETUP_MILLIMETER_SCENE"): ("operation",),
    ("jewelry_setting_build", "PRONG_HEAD"): ("operation", "prong_count", "prong_diameter_mm", "gallery_rail", "cut_gem_seats", "alloy"),
    ("jewelry_setting_build", "BEZEL_SETTING"): ("operation", "bezel_wall_mm", "bezel_taper_deg", "open_for_setting", "alloy"),
    ("jewelry_setting_build", "PAVE_CURVE"): ("operation", "pave_mode", "gem_cut", "gem_species", "start_gem_mm", "end_gem_mm", "gap_mm", "alloy"),
    ("jewelry_setting_build", "RING_ENGRAVE"): ("operation", "engrave_text", "engrave_depth_mm", "engrave_inside", "apply_boolean", "alloy"),
    ("jewelry_setting_build", "SEAT_CUT"): ("operation", "host_object", "gem_object"),
    ("jewelry_preflight", "PREFLIGHT_CHECK"): ("operation", "alloy", "min_wall_mm", "overhang_deg", "create_heatmap"),
    ("jewelry_preflight", "METAL_WEIGHT"): ("operation", "alloy", "shrinkage_pct"),
    ("jewelry_preflight", "THICKEN_THIN_WALLS"): ("operation", "min_wall_mm"),
    ("jewelry_preflight", "SPEC_REPORT"): ("operation", "alloy", "report_format", "output_dir"),
    ("jewelry_preflight", "EXPORT_CASTING"): ("operation", "export_format", "shrinkage_pct", "boolean_union_metals", "filepath"),
}


def param_fields(kind, parameters=None):
    if isinstance(parameters, dict):
        op = parameters.get("operation")
        if (kind, op) in _OP_PARAM_FIELDS:
            return _OP_PARAM_FIELDS[(kind, op)]
    spec = ANGELO_EXACT.get(kind)
    if spec is not None:
        return spec[3]
    wrapped = WRAPPED_ANGELO_UI.get(kind)
    if wrapped is not None:
        return wrapped[1]
    return ()
