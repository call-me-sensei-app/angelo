# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v2.7.0 + v3.0.0 learn-mode routes merged into learn_routes_angelo (NO_NUMPY_OK)."""

from . import learn_routes_angelo_text as _lt
from .ui_text import n_

_lt.ANGELO_TITLES.update({
    "foliage_studio": n_("Foliage Studio Brush & Biome"),
    "foliage_generate": n_("Photo-to-Foliage Plant Generator"),
    "stylized_hair_texture": n_("Hair Texture Strand Painter"),
    "game_dev": n_("Game Dev Studio"),
    "game_cage_bake": n_("Game Cage PBR Map Baker"),
    "game_lod_impostor": n_("Auto-LOD Chain & Octahedral Impostor"),
    "game_collision_hulls": n_("Game Collision Hulls"),
    "game_uv_kit": n_("Game Lightmap UV2, Texel & Trim Kit"),
    "game_preflight_export": n_("Game Asset Pre-Export Check & Retarget"),
    "arch_cad": n_("CAD & Architecture Studio"),
    "arch_bim_build": n_("Parametric BIM Building Element"),
    "arch_ifc_io": n_("IFC 4.3 OpenBIM Import / Export"),
    "arch_sun_study": n_("NOAA Solar Sky & Daylight Heatmap"),
    "arch_2d_drawing": n_("3D Section Cut & 2D Architectural Plans"),
    "arch_site_context": n_("Architectural Site Context & IES Lights"),
    "mpm_continuum_sim": n_("MLS-MPM Snow, Sand & Continuum Physics"),
    "wedge_dependency_graph": n_("Parameter Wedge Dependency Graph"),
    "digital_asset_package": n_("Digital Asset (.angelo-asset) Package"),
    "edit_poly_stack": n_("Procedural Poly Stack & Quad Chamfer"),
    "modular_rail_sweep": n_("Modular Spline Rail Sweep"),
    "frustum_scatter": n_("Camera-Frustum Culled Scatter"),
    "anim_polish_ops": n_("Animation Gimbal Filter, Arcs & Pose Tools"),
    "scene_checkpoint": n_("Named Scene Checkpoint"),
    "scene_verify_snapshot": n_("Scene Verification Snapshot & Audit"),
    "action_catalog_search": n_("Studio Command Palette & Action Search"),
})

_lt.ANGELO_PATH_LABELS.update({
    "game_dev": n_("Game Dev Studio"),
    "arch_cad": n_("CAD & Architecture Studio"),
})

_lt.ANGELO_NOTES.update({
    "game_dev_card": n_("Open Game Dev Studio from View > Angelo, F3, or Studio Command Palette (Ctrl+Shift+K) for Cage Bake, UV/Trim, LODs, Hulls, Preflight & Live Engine Link."),
    "arch_cad_card": n_("Open CAD & Architecture Studio from View > Angelo, F3, or Studio Command Palette (Ctrl+Shift+K) for STEP/DXF import, Attribute Inspector, BIM, IFC, Section Cut & Sun Studies."),
    "studio_palette_note": n_("Press Ctrl+Shift+K (Cmd+Shift+K on macOS) or open Studio Command Palette from View > Angelo to search any Angelo studio tool."),
})

V300_ANGELO_ROUTES = {
    "multiphysics_coupled_sim": (
        "multiphysics_coupled_sim", ("plus", "model", "v27_physics"), "OBJECT",
        ("cloth_objects", "strand_objects", "rigid_objects", "material_preset", "frames", "enable_tearing"),
        "v27_physics_card",
    ),
    "material_fracture_sim": (
        "material_fracture_sim", ("plus", "model", "v27_physics"), "OBJECT",
        ("material_type", "shard_count", "impact_point", "impact_impulse_ns", "glue_strength_mpa", "sim_frames"),
        "v27_physics_card",
    ),
    "neural_deformer_ops": (
        "neural_deformer_ops", ("plus", "rig", "v27_char"), "OBJECT",
        ("operation", "armature", "pose_samples", "hidden_basis", "export_path"),
        "v27_char_card",
    ),
    "groom_stack_ops": (
        "groom_stack_ops", ("plus", "rig", "v27_char"), "OBJECT",
        ("groom_type", "strand_count", "length", "clump_strength", "curl_amplitude", "frizz_strength", "sim_frames"),
        "v27_char_card",
    ),
    "mesh_to_hair_groom": (
        "mesh_to_hair_groom", ("plus", "rig", "v27_char"), "OBJECT",
        ("scalp_object", "output_mode", "chroma_key_mode", "strand_count", "macro_lock_count", "child_multiplier", "hair_shader"),
        "v27_char_card",
    ),
    "creature_rig_locomotion": (
        "creature_rig_locomotion", ("plus", "rig", "v27_char"), "OBJECT",
        ("creature_type", "rig_name", "leg_count", "terrain_object", "generate_walk_cycle", "cycle_frames"),
        "v27_char_card",
    ),
    "terrain_erosion_sim": (
        "terrain_erosion_sim", ("plus", "model", "v27_physics"), "OBJECT",
        ("grid_size", "terrain_size_m", "height_scale", "hydraulic_steps", "thermal_steps", "talus_angle_deg"),
        "v27_physics_card",
    ),
    "crowd_navmesh_sim": (
        "crowd_navmesh_sim", ("plus", "model", "v27_physics"), "OBJECT",
        ("terrain_object", "agent_count", "frames", "max_slope_deg", "agent_radius_m"),
        "v27_physics_card",
    ),
    "sculpt_layer_ops": (
        "sculpt_layer_ops", ("plus", "model", "v27_physics"), "OBJECT",
        ("operation", "layer_name", "strength", "muted", "solo", "mask_vertex_group"),
        "v27_physics_card",
    ),
    "proc_texture_graph": (
        "proc_texture_graph", ("plus", "model", "pbr_paint"), "OBJECT",
        ("pattern", "resolution", "scale", "detail", "material_name"),
        "pbr_paint_card",
    ),
    "geonodes_math_expr": (
        "geonodes_math_expr", ("plus", "model", "v30_fluids"), "OBJECT",
        ("expression", "output_target", "attribute_name", "modifier_name"),
        "v30_fluids_card",
    ),
    "attribute_visualizer": (
        "attribute_visualizer", ("plus", "model", "arch_cad"), "OBJECT",
        ("attribute_name", "mode", "palette", "arrow_scale"),
        "arch_cad_card",
    ),
    "cad_import_ops": (
        "cad_import_ops", ("plus", "model", "arch_cad"), "OBJECT",
        ("format", "filepath", "unit_scale_m", "create_live_dimensions", "object_name"),
        "arch_cad_card",
    ),
    "fluid_smoke_fire_sim": (
        "fluid_smoke_fire_sim", ("plus", "model", "v30_fluids"), "OBJECT",
        ("domain_name", "sim_mode", "grid_res", "frames", "buoyancy", "vorticity", "fuel_rate"),
        "v30_fluids_card",
    ),
    "fluid_liquid_sim": (
        "fluid_liquid_sim", ("plus", "model", "v30_fluids"), "OBJECT",
        ("liquid_name", "particle_count", "frames", "viscosity", "collider_objects", "surface_mesh"),
        "v30_fluids_card",
    ),
    "field_particle_sim": (
        "field_particle_sim", ("plus", "model", "v30_fluids"), "OBJECT",
        ("system_name", "emitter_object", "particle_count", "frames", "drag", "fields"),
        "v30_fluids_card",
    ),
    "usd_stage_edit": (
        "usd_stage_edit", ("plus", "create", "render", "v30_pipeline"), "OBJECT",
        ("operation", "stage_path", "prim_path", "sublayer_path", "variant_set", "variant_name", "payload_path"),
        "v30_pipeline_card",
    ),
    "batch_pipeline_flow": (
        "batch_pipeline_flow", ("plus", "create", "render", "v30_pipeline"), "OBJECT",
        ("input_files", "output_dir", "steps", "max_triangles", "decimate_ratio", "dry_run"),
        "v30_pipeline_card",
    ),
    "engine_asset_link": (
        "engine_asset_link", ("plus", "model", "game_dev"), "OBJECT",
        ("operation", "modifier_name", "target_engine", "output_dir", "stream_glb"),
        "game_dev_card",
    ),
    "flesh_dynamic_sim": (
        "flesh_dynamic_sim", ("plus", "rig", "flesh"), "OBJECT",
        ("armature", "collider_objects", "tissue_preset", "frames", "inertia_scale", "slide_strength"),
        "flesh_card",
    ),
    "time_editor_clips": (
        "time_editor_clips", ("plus", "rig", "v27_char"), "OBJECT",
        ("operation", "armature", "clip_a_action", "clip_b_action", "root_bone", "blend_frames", "speed_scale"),
        "v27_char_card",
    ),
    "heavy_scene_perf": (
        "heavy_scene_perf", ("plus", "create", "render", "v30_pipeline"), "OBJECT",
        ("operation", "poly_threshold", "active_object", "target_object"),
        "v30_pipeline_card",
    ),
    "deep_exr_exchange": (
        "deep_exr_exchange", ("plus", "create", "render", "v30_pipeline"), "OBJECT",
        ("operation", "output_dir", "frame_start", "frame_end", "depth_slices", "include_null_objects"),
        "v30_pipeline_card",
    ),
    "foliage_studio": (
        "foliage_studio", ("plus", "model", "foliage_studio"), "OBJECT",
        ("operation", "system_object", "surface_object", "plant_objects", "species_name", "radius_m", "density"),
        "foliage_studio_sidebar",
    ),
    "foliage_generate": (
        "foliage_generate", ("plus", "model", "foliage_studio"), "OBJECT",
        ("photo_path", "plant_name", "shape", "budget", "add_to_palette", "add_lods"),
        "foliage_studio_sidebar",
    ),
    "garment_pattern_graph": (
        "garment_pattern_graph", ("plus", "model", "garment_studio"), "OBJECT",
        ("operation", "alias", "template", "body_object", "garment_object", "panels", "seams",
         "panel_id", "seam_id", "fabric_preset", "behavior", "sim_frames", "snapshot_mode", "snapshot_name"),
        "garment_studio_card",
    ),
    "jewelry_ring_build": (
        "jewelry_ring_build", ("plus", "model", "jewelry_studio"), "OBJECT",
        ("operation", "size_system", "size_value", "profile", "width_top_mm", "thickness_top_mm", "alloy"),
        "jewelry_studio_card",
    ),
    "jewelry_gem_build": (
        "jewelry_gem_build", ("plus", "model", "jewelry_studio"), "OBJECT",
        ("cut", "species", "size_mm", "carat", "host_ring", "create_cutter"),
        "jewelry_studio_card",
    ),
    "jewelry_setting_build": (
        "jewelry_setting_build", ("plus", "model", "jewelry_studio"), "OBJECT",
        ("operation", "prong_count", "bezel_wall_mm", "pave_mode", "gap_mm", "engrave_text", "alloy"),
        "jewelry_studio_card",
    ),
    "jewelry_preflight": (
        "jewelry_preflight", ("plus", "model", "jewelry_studio"), "OBJECT",
        ("operation", "alloy", "min_wall_mm", "shrinkage_pct", "export_format"),
        "jewelry_studio_card",
    ),
    # Wave 1E / 2A / 3A / 3B: Game Dev Studio, CAD & Arch Studio, Pro DCC, Agent UX & Hair Texture
    "game_cage_bake": (
        "game_cage_bake", ("plus", "model", "game_dev"), "OBJECT",
        ("high_poly_object", "cage_offset_m", "resolution", "maps", "ray_samples", "output_dir"),
        "game_dev_card",
    ),
    "game_lod_impostor": (
        "game_lod_impostor", ("plus", "model", "game_dev"), "OBJECT",
        ("lod_ratios", "protect_uv_seams", "protect_joints", "bake_octahedral_impostor", "impostor_resolution"),
        "game_dev_card",
    ),
    "game_collision_hulls": (
        "game_collision_hulls", ("plus", "model", "game_dev"), "OBJECT",
        ("mode", "max_hulls", "concavity_threshold", "naming_convention", "clearance_check"),
        "game_dev_card",
    ),
    "game_uv_kit": (
        "game_uv_kit", ("plus", "model", "game_dev"), "OBJECT",
        ("operation", "target_texel_density_px_per_m", "texture_resolution", "lightmap_padding_px", "trim_strips", "orm_layout"),
        "game_dev_card",
    ),
    "game_preflight_export": (
        "game_preflight_export", ("plus", "model", "game_dev"), "OBJECT",
        ("operation", "target_profile", "target_objects", "armature", "max_triangles", "max_bone_influences", "output_dir"),
        "game_dev_card",
    ),
    "arch_bim_build": (
        "arch_bim_build", ("plus", "model", "arch_cad"), "OBJECT",
        ("element_type", "element_name", "host_wall", "height_m", "thickness_m", "width_m", "storey_name"),
        "arch_cad_card",
    ),
    "arch_ifc_io": (
        "arch_ifc_io", ("plus", "model", "arch_cad"), "OBJECT",
        ("operation", "filepath", "project_name", "site_lat_deg", "site_lon_deg", "target_objects"),
        "arch_cad_card",
    ),
    "arch_sun_study": (
        "arch_sun_study", ("plus", "model", "arch_cad"), "OBJECT",
        ("operation", "latitude_deg", "longitude_deg", "month", "day", "hour_local", "probe_object"),
        "arch_cad_card",
    ),
    "arch_2d_drawing": (
        "arch_2d_drawing", ("plus", "model", "arch_cad"), "OBJECT",
        ("operation", "view_type", "cut_height_m", "scale_denom", "export_format", "output_dir", "target_objects"),
        "arch_cad_card",
    ),
    "arch_site_context": (
        "arch_site_context", ("plus", "model", "arch_cad"), "OBJECT",
        ("operation", "gis_path", "geojson_path", "layer", "height_field", "site_radius_m", "building_count", "kelvin", "lumens", "ies_preset"),
        "arch_cad_card",
    ),
    "mpm_continuum_sim": (
        "mpm_continuum_sim", ("plus", "model", "v27_physics"), "OBJECT",
        ("continuum_material", "sim_name", "particle_count", "grid_res", "frames", "substeps"),
        "v27_physics_card",
    ),
    "wedge_dependency_graph": (
        "wedge_dependency_graph", ("plus", "create", "render", "v30_pipeline"), "OBJECT",
        ("target_object", "wedge_param", "wedge_values", "output_dir", "max_workers"),
        "v30_pipeline_card",
    ),
    "digital_asset_package": (
        "digital_asset_package", ("plus", "create", "render", "v30_pipeline"), "OBJECT",
        ("operation", "filepath", "source_object", "instance_name"),
        "v30_pipeline_card",
    ),
    "edit_poly_stack": (
        "edit_poly_stack", ("plus", "model", "pro_scene"), "OBJECT",
        ("operation", "selection_criteria", "angle_deg", "chamfer_width_m", "chamfer_segments", "extrude_distance_m"),
        "pro_scene_card",
    ),
    "modular_rail_sweep": (
        "modular_rail_sweep", ("plus", "model", "pro_scene"), "OBJECT",
        ("rail_name", "segment_length_m", "rail_height_m", "rail_thickness_m", "add_end_caps"),
        "pro_scene_card",
    ),
    "frustum_scatter": (
        "frustum_scatter", ("plus", "model", "pro_scene"), "OBJECT",
        ("surface_object", "instance_object", "camera_object", "candidate_count", "min_spacing_m", "max_slope_deg"),
        "pro_scene_card",
    ),
    "anim_polish_ops": (
        "anim_polish_ops", ("plus", "rig", "animator_pack"), "OBJECT",
        ("operation", "target_object", "frame_start", "frame_end", "pose_name", "weight_mode"),
        "animator_pack_card",
    ),
    "scene_checkpoint": (
        "scene_checkpoint", ("plus", "create", "render", "v30_pipeline"), "OBJECT",
        ("operation", "checkpoint_name", "compare_to"),
        "v30_pipeline_card",
    ),
    "scene_verify_snapshot": (
        "scene_verify_snapshot", ("plus", "create", "render", "v30_pipeline"), "OBJECT",
        ("compare_checkpoint", "budget_max_triangles", "contact_sheet_path", "check_uvs", "check_manifold"),
        "v30_pipeline_card",
    ),
    "action_catalog_search": (
        "action_catalog_search", ("plus", "create", "render", "v30_pipeline"), "OBJECT",
        ("query", "category", "limit"),
        "studio_palette_note",
    ),
    "stylized_hair_texture": (
        "stylized_hair_texture", ("plus", "model", "stylized_hair"), "OBJECT",
        ("operation", "layer_name", "palette", "direction"),
        "hair_card",
    ),
}

V300_ANGELO_PREFIXES = (
    ("multiphysics_", "multiphysics_coupled_sim", ("plus", "model", "v27_physics"), "OBJECT", "v27_physics_card"),
    ("material_fracture_", "material_fracture_sim", ("plus", "model", "v27_physics"), "OBJECT", "v27_physics_card"),
    ("neural_deformer_", "neural_deformer_ops", ("plus", "rig", "v27_char"), "OBJECT", "v27_char_card"),
    ("groom_stack_", "groom_stack_ops", ("plus", "rig", "v27_char"), "OBJECT", "v27_char_card"),
    ("mesh_to_hair_", "mesh_to_hair_groom", ("plus", "rig", "v27_char"), "OBJECT", "v27_char_card"),
    ("creature_rig_", "creature_rig_locomotion", ("plus", "rig", "v27_char"), "OBJECT", "v27_char_card"),
    ("terrain_erosion_", "terrain_erosion_sim", ("plus", "model", "v27_physics"), "OBJECT", "v27_physics_card"),
    ("crowd_navmesh_", "crowd_navmesh_sim", ("plus", "model", "v27_physics"), "OBJECT", "v27_physics_card"),
    ("sculpt_layer_", "sculpt_layer_ops", ("plus", "model", "v27_physics"), "OBJECT", "v27_physics_card"),
    ("proc_texture_", "proc_texture_graph", ("plus", "model", "pbr_paint"), "OBJECT", "pbr_paint_card"),
    ("geonodes_math_", "geonodes_math_expr", ("plus", "model", "v30_fluids"), "OBJECT", "v30_fluids_card"),
    ("attribute_visualizer", "attribute_visualizer", ("plus", "model", "arch_cad"), "OBJECT", "arch_cad_card"),
    ("cad_import_", "cad_import_ops", ("plus", "model", "arch_cad"), "OBJECT", "arch_cad_card"),
    ("fluid_smoke_", "fluid_smoke_fire_sim", ("plus", "model", "v30_fluids"), "OBJECT", "v30_fluids_card"),
    ("fluid_liquid_", "fluid_liquid_sim", ("plus", "model", "v30_fluids"), "OBJECT", "v30_fluids_card"),
    ("field_particle_", "field_particle_sim", ("plus", "model", "v30_fluids"), "OBJECT", "v30_fluids_card"),
    ("usd_stage_", "usd_stage_edit", ("plus", "create", "render", "v30_pipeline"), "OBJECT", "v30_pipeline_card"),
    ("batch_pipeline_", "batch_pipeline_flow", ("plus", "create", "render", "v30_pipeline"), "OBJECT", "v30_pipeline_card"),
    ("engine_asset_", "engine_asset_link", ("plus", "model", "game_dev"), "OBJECT", "game_dev_card"),
    ("flesh_dynamic_", "flesh_dynamic_sim", ("plus", "rig", "flesh"), "OBJECT", "flesh_card"),
    ("time_editor_", "time_editor_clips", ("plus", "rig", "v27_char"), "OBJECT", "v27_char_card"),
    ("heavy_scene_", "heavy_scene_perf", ("plus", "create", "render", "v30_pipeline"), "OBJECT", "v30_pipeline_card"),
    ("deep_exr_", "deep_exr_exchange", ("plus", "create", "render", "v30_pipeline"), "OBJECT", "v30_pipeline_card"),
    ("foliage_studio", "foliage_studio", ("plus", "model", "foliage_studio"), "OBJECT", "foliage_studio_sidebar"),
    ("foliage_generate", "foliage_generate", ("plus", "model", "foliage_studio"), "OBJECT", "foliage_studio_sidebar"),
    ("garment_pattern_graph", "garment_pattern_graph", ("plus", "model", "garment_studio"), "OBJECT", "garment_studio_card"),
    ("jewelry_ring_", "jewelry_ring_build", ("plus", "model", "jewelry_studio"), "OBJECT", "jewelry_studio_card"),
    ("jewelry_gem_", "jewelry_gem_build", ("plus", "model", "jewelry_studio"), "OBJECT", "jewelry_studio_card"),
    ("jewelry_setting_", "jewelry_setting_build", ("plus", "model", "jewelry_studio"), "OBJECT", "jewelry_studio_card"),
    ("jewelry_preflight", "jewelry_preflight", ("plus", "model", "jewelry_studio"), "OBJECT", "jewelry_studio_card"),
    ("game_cage_", "game_cage_bake", ("plus", "model", "game_dev"), "OBJECT", "game_dev_card"),
    ("game_lod_", "game_lod_impostor", ("plus", "model", "game_dev"), "OBJECT", "game_dev_card"),
    ("game_collision_", "game_collision_hulls", ("plus", "model", "game_dev"), "OBJECT", "game_dev_card"),
    ("game_uv_", "game_uv_kit", ("plus", "model", "game_dev"), "OBJECT", "game_dev_card"),
    ("game_preflight_", "game_preflight_export", ("plus", "model", "game_dev"), "OBJECT", "game_dev_card"),
    ("game_", "game_dev", ("plus", "model", "game_dev"), "OBJECT", "game_dev_card"),
    ("arch_bim_", "arch_bim_build", ("plus", "model", "arch_cad"), "OBJECT", "arch_cad_card"),
    ("arch_ifc_", "arch_ifc_io", ("plus", "model", "arch_cad"), "OBJECT", "arch_cad_card"),
    ("arch_sun_", "arch_sun_study", ("plus", "model", "arch_cad"), "OBJECT", "arch_cad_card"),
    ("arch_2d_", "arch_2d_drawing", ("plus", "model", "arch_cad"), "OBJECT", "arch_cad_card"),
    ("arch_site_", "arch_site_context", ("plus", "model", "arch_cad"), "OBJECT", "arch_cad_card"),
    ("arch_", "arch_cad", ("plus", "model", "arch_cad"), "OBJECT", "arch_cad_card"),
    ("mpm_", "mpm_continuum_sim", ("plus", "model", "v27_physics"), "OBJECT", "v27_physics_card"),
    ("wedge_", "wedge_dependency_graph", ("plus", "create", "render", "v30_pipeline"), "OBJECT", "v30_pipeline_card"),
    ("digital_asset_", "digital_asset_package", ("plus", "create", "render", "v30_pipeline"), "OBJECT", "v30_pipeline_card"),
    ("edit_poly_", "edit_poly_stack", ("plus", "model", "pro_scene"), "OBJECT", "pro_scene_card"),
    ("modular_rail_", "modular_rail_sweep", ("plus", "model", "pro_scene"), "OBJECT", "pro_scene_card"),
    ("frustum_scatter", "frustum_scatter", ("plus", "model", "pro_scene"), "OBJECT", "pro_scene_card"),
    ("anim_polish_", "anim_polish_ops", ("plus", "rig", "animator_pack"), "OBJECT", "animator_pack_card"),
    ("scene_checkpoint", "scene_checkpoint", ("plus", "create", "render", "v30_pipeline"), "OBJECT", "v30_pipeline_card"),
    ("scene_verify_", "scene_verify_snapshot", ("plus", "create", "render", "v30_pipeline"), "OBJECT", "v30_pipeline_card"),
    ("action_catalog_", "action_catalog_search", ("plus", "create", "render", "v30_pipeline"), "OBJECT", "studio_palette_note"),
)
