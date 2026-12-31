# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Validated minimal example synthesis and fail-closed read-only program execution (NO_NUMPY_OK)."""

import copy

from .agent_catalog_data import SAMPLE_OBJECT_HANDLE, SAMPLE_REF_HANDLE, SAMPLE_REF_HANDLE_2, SAMPLE_SCENE_HANDLE

# Cross-field minimal parameter overrides for actions with semantic validation rules
# that JSON Schema alone cannot capture (conditional mode fields, nonzero vectors, acyclic graphs).
_MINIMAL_PARAM_OVERRIDES = {
    "create_primitive": {"primitive": "CUBE", "size": 2.0, "alias": "cube_1"},
    "transform": {"mode": "SET", "location": [0.0, 0.0, 0.0]},
    "mesh_extrude": {"face_indices": [0], "translation": [0.0, 0.0, 1.0]},
    "mesh_inset": {"face_indices": [0], "thickness": 0.1},
    "mesh_bevel": {"edge_indices": [0], "offset": 0.05, "segments": 1},
    "mesh_merge_by_distance": {"vertex_indices": [0, 1], "distance": 0.001},
    "mesh_subdivide": {"face_indices": [0], "cuts": 1},
    "mesh_delete": {"face_indices": [0], "mode": "FACES"},
    "mesh_bend": {"rise": 0.5, "up": "Z", "segments": 8},
    "modifier_add": {"type": "BEVEL", "settings": {"width": 0.05, "segments": 2}},
    "modifier_configure": {"modifier": "Bevel", "type": "BEVEL", "settings": {"width": 0.05}},
    "shader_nodes": {
        "nodes": [{"id": "bsdf", "type": "BSDF_PRINCIPLED"}, {"id": "out", "type": "OUTPUT_MATERIAL"}],
        "links": [{"from_node": "bsdf", "from_socket": "BSDF", "to_node": "out", "to_socket": "Surface"}],
    },
    "geometry_nodes": {
        "nodes": [{"id": "in", "type": "GROUP_INPUT"}, {"id": "out", "type": "GROUP_OUTPUT"}],
        "links": [{"from_node": "in", "from_socket": "Geometry", "to_node": "out", "to_socket": "Geometry"}],
    },
    "constraint_add": {"type": "COPY_LOCATION", "target": SAMPLE_REF_HANDLE},
    "constraint_configure": {"constraint": "Copy Location", "influence": 1.0},
    "keyframe_insert": {"property": "location", "value": [0.0, 0.0, 0.0], "frame": 1},
    "armature_create": {"alias": "rig_1", "bones": [{"name": "Root", "head": [0.0, 0.0, 0.0], "tail": [0.0, 0.0, 1.0]}]},
    "armature_bind": {"armature": SAMPLE_REF_HANDLE, "groups": [{"bone": "Root", "weights": [{"vertex": 0, "weight": 1.0}]}]},
    "camera_configure": {"settings": {"lens": 50.0}},
    "light_configure": {"settings": {"energy": 100.0}},
    "property_set": {"values": {"show_wire": False}},
    "world_configure": {"strength": 1.0},
    "object_duplicate": {"source": SAMPLE_REF_HANDLE, "alias": "dup_1"},
    "visibility_set": {"hidden": False},
    "curve_points": {"points": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], "spline_type": "BEZIER"},
    "object_convert": {"source": SAMPLE_REF_HANDLE, "alias": "mesh_1"},
    "object_join": {"sources": [SAMPLE_REF_HANDLE]},
    "transform_apply": {"scale": True},
    "property_keyframe": {"values": {"hide_render": False}, "frame": 1},
    "keyframe_delete": {"property": "location", "frame": 1},
    "keyframe_configure": {"interpolation": "BEZIER"},
    "fcurve_modifier": {"property": "location", "mode": "ADD", "type": "CYCLES"},
    "keyframe_copy": {"source": SAMPLE_REF_HANDLE},
    "nla_edit": {"operation": "TRACK_ADD", "track": "BaseTrack"},
    "marker_edit": {"operation": "ADD", "name": "Beat1", "frame": 1},
    "anim_layer": {"operation": "ADD", "layer": "AdditiveLayer"},
    "shape_key_add": {"name": "Smile", "value": 0.0, "slider_min": 0.0, "slider_max": 1.0},
    "shape_key_value": {"name": "Smile", "value": 0.5},
    "shape_key_sync": {"targets": [SAMPLE_REF_HANDLE]},
    "shape_key_batch": {"mode": "SET_VALUES", "values": {"Smile": 0.5}},
    "create_object": {"type": "EMPTY", "alias": "empty_1"},
    "bone_set": {"bone": "Root", "location": [0.0, 0.0, 0.0]},
    "hand_grab_prop": {"props": [SAMPLE_REF_HANDLE], "mode": "WRAP"},
    "particle_set": {"modifier": "ParticleSystem", "settings": {"count": 100}},
    "operator_run": {"operator": "object.shade_smooth"},
    "node_edit": {"material": "Material", "edits": [{"op": "add", "node": "HueSat", "type": "ShaderNodeHueSaturation"}]},
    "batch": {"sources": [SAMPLE_REF_HANDLE], "at": [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]]},
    "object_align": {"mode": "ON", "reference": SAMPLE_REF_HANDLE},
    "mesh_boolean": {"operation": "DIFFERENCE", "cutter": SAMPLE_REF_HANDLE},
    "pattern_linear": {"count": 2, "offset": [1.0, 0.0, 0.0]},
    "anime_garment_fit": {"garment_preset": "PLEATED_SKIRT"},
    "stylized_hair_wall": {"guide_points": [[[0.0, 0.0, 1.0], [0.0, 0.0, 0.5], [0.0, 0.0, 0.0]],
                                            [[0.1, 0.0, 1.0], [0.1, 0.0, 0.5], [0.1, 0.0, 0.0]]]},
    "stylized_hair_spec": {
        "head_object": SAMPLE_REF_HANDLE, "cameras": [SAMPLE_REF_HANDLE_2], "camera_views": ["front"], "alias": "hair_1",
        "spec_json": '{"layers":[{"name":"Fringe","locks":[{"id":"Lock1","view":"front","center_px":[[0,1],[4,10]],"widths_px":[3,0]}]}]}',
    },
    "hair_multiview_trace": {
        "traces": [
            {"view": "FRONT", "center_px": [[0.5, 0.2], [0.5, 0.8]], "coord_space": "NORMALIZED"},
            {"view": "LEFT", "center_px": [[0.5, 0.2], [0.5, 0.8]], "coord_space": "NORMALIZED"},
        ],
        "alias": "hair_lock_1",
    },
    "create_lathe": {"profile": [[0.2, 0.0], [0.2, 1.0]], "alias": "lathe_1"},
    "create_sweep": {"path": [[0.0, 0.0, 0.0], [0.0, 0.0, 1.0]], "alias": "sweep_1"},
    "scene_studio_setup": {"subjects": [SAMPLE_REF_HANDLE]},
    "object_place_on_surface": {"surface": SAMPLE_REF_HANDLE},
    "object_arrange": {"sources": [SAMPLE_REF_HANDLE], "mode": "RING", "count": 4, "radius": 1.0},
    "cloth_refit_avatar": {"body_object": SAMPLE_REF_HANDLE},
    "cloth_refit_multilayer": {"body_object": SAMPLE_REF_HANDLE, "garments": [SAMPLE_REF_HANDLE_2]},
    "cloth_refit_clipping_fix": {"body_object": SAMPLE_REF_HANDLE},
    "cloth_refit_export_toggle": {"body_object": SAMPLE_REF_HANDLE},
    "garment_pattern_create": {"body_object": SAMPLE_REF_HANDLE, "alias": "garment_1"},
    "garment_sew_drape": {"body_object": SAMPLE_REF_HANDLE},
    "garment_quad_finalize": {"body_object": SAMPLE_REF_HANDLE},
    "garment_procedural_shell": {"operation": "EXTRACT_BODY_SHELL", "body_object": SAMPLE_REF_HANDLE},
    "character_conform": {"operation": "INSPECT"},
    "rig_transfer": {"operation": "INSPECT"},
    "anim_leg_antipop": {"operation": "INSPECT"},
    "anim_sliders": {"mode": "SMOOTH_HARSH", "factor": -0.35},
    "anim_motion_tools": {"operation": "SELECTION_SET_INSPECT"},
    "scene_take_manage": {"operation": "LIST"},
    "mograph_tracer": {"target_objects": [SAMPLE_REF_HANDLE]},
    "instanced_modifier_sync": {"operation": "LINK_MODIFIER", "source_object": "HeroMesh", "target_objects": ["CopyMesh"]},
    "multi_object_property_edit": {"target_objects": ["HeroMesh"], "property_name": "SHOW_WIRE", "bool_value": True},
    "multiphysics_coupled_sim": {"cloth_objects": [SAMPLE_REF_HANDLE], "frames": 16},
    "cad_import_ops": {"format": "STEP", "filepath": "/tmp/part.step"},
    "batch_pipeline_flow": {"input_files": ["/tmp/asset.blend"], "output_dir": "/tmp/angelo_out"},
    "engine_asset_link": {"operation": "INSPECT_PARAMS", "target_object": "HeroMesh"},
    "time_editor_clips": {"operation": "TIME_WARP", "armature": "Rig", "clip_a_action": "Walk"},
    "scene_checkpoint": {"operation": "SAVE", "checkpoint_name": "before_edit"},
    "action_catalog_search": {"query": "extrude", "limit": 6},
    "garment_pattern_graph": {"operation": "INSPECT", "garment_object": SAMPLE_REF_HANDLE},
    "body_pose": {"targets": ["HIPS"]},
    "rig_retarget": {"source": SAMPLE_REF_HANDLE},
    "root_motion_extract": {"mode": "ROOT"},
    "mesh_from_data": {"alias": "mesh_1", "verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], "faces": [[0, 1, 2, 3]]},
    "mesh_profile": {"op": "EXTRUDE", "alias": "prof_1", "profile": {"kind": "RECT", "width": 1.0, "height": 1.0}, "depth": 0.5},
    "mesh_heightfield": {"alias": "hf_1", "size": [4.0, 4.0], "resolution": [8, 8], "height": "=0.2*sin(x)"},
    "mesh_parametric": {"alias": "param_1", "u_steps": 8, "v_steps": 8, "x": "=u", "y": "=v", "z": "=0"},
    "repeat": {"pattern": "GRID", "primitive": {"primitive": "CUBE", "size": 0.5}, "grid": [2, 2, 1], "step": [1.0, 1.0, 0.0]},
    "scene_assemble": {"assembly_id": "asm_1", "parts": [{"key": "p1", "primitive": "CUBE"}]},
    "generate": {"generator": "STAIRS", "alias": "stairs_1", "params": {"steps": 4}},
    "bones_from_data": {"bones": [{"name": "Root", "head": [0, 0, 0], "tail": [0, 0, 1]}]}, "bone_constraint_manage": {"operation": "ADD", "bone": "Root", "constraint_type": "LIMIT_ROTATION"},
    "ik_setup": {"tip_bone": "Shin", "chain_length": 2}, "skin_bind": {"armature": SAMPLE_REF_HANDLE, "method": "AUTO"}, "weights_op": {"operation": "NORMALIZE_ALL"},
    "driver_set": {"operation": "SET", "data_path": "location", "index": 2, "driver_type": "AVERAGE"}, "keyframes_set": {"mode": "TABLE", "data_path": "location", "keys": [[1, 0.0], [24, 1.0]]},
    "material_pbr_setup": {"base_color": [0.8, 0.2, 0.2, 1.0], "roughness": 0.4}, "node_graph_patch": {"domain": "MATERIAL", "steps": [{"op": "add", "node": "Hue", "type": "ShaderNodeHueSaturation"}]},
    "image_manage": {"operation": "NEW", "image_name": "Tex", "width": 64, "height": 64}, "attribute_fill": {"operation": "FILL", "name": "mask", "domain": "POINT", "data_type": "FLOAT", "fill_mode": "UNIFORM", "value": 1.0},
    "gp_draw": {"operation": "STROKES_ADD", "strokes": [{"points": [[0, 0, 0], [1, 0, 0]]}]}, "rigidbody_setup": {"operation": "WORLD_SETUP", "substeps_per_frame": 10}, "scene_hygiene_ops": {"operation": "ORPHANS_PURGE", "dry_run": True},
    "fracture_edge_damage": {"operation": "APPLY", "preset": "CONCRETE_BLOCK", "edge_damage": True, "chip_depth": 0.025}, "fracture_bake_shards": {"explode": 0.05, "add_rigid_body": True, "collision_shape": "MESH", "keep_source_hidden": True}, "motion_prompt_timeline": {"operation": "ADD", "text": "A person walks forward", "seconds": 3.0}, "motion_preview_mannequin": {"operation": "CREATE", "reuse_existing": True}, "motion_backend_inspect": {"engine": "AUTO"},
    "hand_motion_catalog": {"query": "wave", "group": "ALL", "limit": 8}, "hand_motion_apply": {"clip_id": "Wave", "side": "BOTH", "apply_mode": "NLA_LAYER"},
    "face_eye_motion": {"operation": "FULL_EYE_LIVE", "use_active_camera": True}, "char_pose_support": {"operation": "SUPPORT_LOCK", "plane_normal": [0.0, 0.0, 1.0], "plane_offset": 0.0},
    "char_portrait_skin_bake": {"photo_path": "/tmp/portrait.png", "resolution": 512}, "char_lod_chain": {"ratios": [0.55, 0.28, 0.14]},
    "gltf_conformance_check": {"filepath": "/tmp/character.glb", "profile": "GAME_STANDARD", "sanitize": False},
    "create_hair_cards": {"preset": "LAYERED_BOB", "color_preset": "CHESTNUT", "tri_budget": 24000, "alias": "hair_cards_1"},
    "edit_hair_cards": {"ops": [{"op": "set", "path": "macros.length", "value": "1.15"}], "preserve_locked": True},
    "view_hair_cards": {"mode": "SOLID"},
    "inspect_hair_cards": {"include": ["audit", "recipe"]},
    "hair_refit_avatar": {"target_head": SAMPLE_REF_HANDLE, "mode": "SHAPE_KEY"},
    "image_to_pbr": {"operation": "GENERATE", "filepath": "/tmp/surface.png"},
    "asset_import": {"path": "/tmp/asset.glb", "format": "GLTF"},
    "asset_export": {"path": "/tmp/asset.glb", "format": "GLTF"},
    "mesh_loop_cut": {"edge_indices": [0], "cuts": 1},
    "fcurve_edit": {"operation": "SET_INTERPOLATION", "data_path": "location", "interpolation": "BEZIER"},
    "sim_cache_manage": {"operation": "INSPECT", "cache_dir": "Caches/AngeloSim"},
    "fluid_liquid_sim": {"preset": "ESPRESSO_POUR", "quality_tier": "DRAFT", "frames": 8, "cache_sequence": True, "alias": "cup"},
    "fluid_whitewater_sim": {"liquid_object": "$cup", "bubble_mode": "SURFACE_BUBBLES", "bubble_count": 32},
    "fluid_vdb_sequence": {"sim_mode": "STEAM_PLUME", "advection_mode": "BFECC", "liquid_object": "$cup", "frames": 8, "output_dir": "Exports/AngeloVDB"},
    "gnm_head_studio": {"operation": "PACK_STATUS"},
    "char_foot_contact": {"operation": "INSPECT"},
    "hair_dynamics_sim": {"operation": "INSPECT", "groom_object": "Groom"},
    "dcc_parity_tools": {"operation": "PRESERVE_UVS", "enabled": True},
    "pose_library_ops": {"operation": "LIST"},
    "vat_livelink_ops": {"operation": "VAT_BAKE", "vat_mode": "SOFT_BODY", "frame_start": 1, "frame_end": 4, "output_dir": "Exports/AngeloVAT"},
    "arch_interior_suite": {"operation": "FLOOR_GENERATOR", "floor_pattern": "HERRINGBONE", "room_width_m": 4.0, "room_depth_m": 3.0},
    "print_prep_ops": {"operation": "OVERHANG_HEATMAP", "overhang_angle_deg": 45.0},
    "treegen_studio": {"operation": "CATALOG", "query": "Oak", "kind": "tree"},
    "camera_studio_ops": {"operation": "INSPECT"},
    "render_queue_ops": {"operation": "STATUS"},
    "game_ready_pipeline": {"operation": "INSPECT"},
    "avatar_optimize_ops": {"operation": "ANALYZE", "platform": "VRCHAT_PC"},
    "audio_spectrum_ops": {"operation": "INSPECT"},
    "motion_path_ops": {"operation": "SAMPLE_PATH"},
    "product_viz_ops": {"operation": "LIST_TEMPLATES"},
    "material_manager_ops": {"operation": "LIST"},
    "photo_peel_ops": {"operation": "LIST_SWATCHES"},
    "mocap_studio_ops": {"operation": "HELP"},
    "vfx_matchmove_ops": {"operation": "INSPECT"},
    "bake_skew_cage_ops": {"operation": "MATCH_BY_NAME"},
    "cad_sketcher_ops": {"operation": "INSPECT"},
    "vehicle_mech_rig_ops": {"operation": "INSPECT"},
    "vram_relink_ops": {"operation": "INSPECT"},
    "botanical_growth_ops": {"operation": "INSPECT"},
    "roads_facades_ops": {"operation": "INSPECT"},
    "storyboard_previs_ops": {"operation": "INSPECT"},
    "lidar_scan_ops": {"operation": "INSPECT"},
    "lookdev_turntable_ops": {"operation": "INSPECT"},
    "shader_translate_ops": {"operation": "INSPECT"},
    "gsplat_studio_ops": {"operation": "INSPECT"},
    "puppet_25d_ops": {"operation": "INSPECT"},
    "rig_anim_studio_ops": {"operation": "INSPECT"},
    "gsplat_rig_ops": {"operation": "INSPECT"},
    "weathering_ops": {"operation": "INSPECT"},
    "motion_ref_deck_ops": {"operation": "INSPECT"},
    "cornea_eye_ops": {"operation": "INSPECT"},
    "twist_corrective_ops": {"operation": "INSPECT"},
    "painterly_foliage_ops": {"operation": "INSPECT"},
    "body_jiggle_ops": {"operation": "INSPECT"},
    "blend_compact_ops": {"operation": "ANALYZE"},
    "cad_bim_remodel_ops": {"operation": "DIAGNOSE"},
    "subd_cage_ops": {"operation": "AUDIT"},
    "vfx_shot_ops": {"operation": "HELP"},
    "crowd_studio_ops": {"operation": "INSPECT"},
    "painterly_studio_ops": {"operation": "INSPECT"},
    "vrm_studio_ops": {"operation": "INSPECT"},
}

# Explicit, fail-closed allow-list of pure read-only scene-program operations.
# Any action or sub-operation not listed here remains gated by Angelo's approval & staging system.
READ_ONLY_ALWAYS_KINDS = frozenset({"action_catalog_search", "anime_character_check", "char_measure", "motion_backend_inspect", "hand_motion_catalog", "inspect_hair_cards"})
READ_ONLY_OP_VALUES = {
    "scene_checkpoint": ("operation", frozenset({"LIST", "DIFF"})),
    "character_conform": ("operation", frozenset({"INSPECT", "REPAIR_PROXY"})),
    "rig_transfer": ("operation", frozenset({"INSPECT"})),
    "anim_leg_antipop": ("operation", frozenset({"INSPECT", "LIVE_SOFT_IK_INSPECT"})),
    "anim_motion_tools": ("operation", frozenset({"SELECTION_SET_INSPECT", "PATH_INSPECT", "MULTI_PIVOT_INSPECT"})),
    "scene_take_manage": ("operation", frozenset({"LIST"})),
    "light_mixer_adjust": ("operation", frozenset({"LIST"})),
    "openpbr_material": ("operation", frozenset({"INSPECT"})),
    "playback_cache_manage": ("operation", frozenset({"STATUS"})),
    "usd_stage_edit": ("operation", frozenset({"INSPECT_STAGE", "INSPECT_TREE"})),
    "engine_asset_link": ("operation", frozenset({"INSPECT_PARAMS"})),
    "arch_ifc_io": ("operation", frozenset({"INSPECT_IFC"})),
    "digital_asset_package": ("operation", frozenset({"INSPECT_ASSET"})),
    "foliage_studio": ("operation", frozenset({"LIST_LIBRARY", "DESCRIBE"})),
    "garment_pattern_graph": ("operation", frozenset({"INSPECT", "SUGGEST_SEAMS", "TAILOR_INSPECT"})),
    "garment_pattern_tools": ("operation", frozenset({"MEASURE_EASE", "MEASURE_TAPE"})),
    "garment_procedural_shell": ("operation", frozenset({"YARN_WEAVE_INSPECT", "COSTUME_TRIM_INSPECT", "FINISHED_VIEW_INSPECT", "TAILOR_INSPECT"})),
    "deformable_physics_sim": ("operation", frozenset({"INSPECT_IPC", "INSPECT_SWEEP", "CHECK_FIT_SLIDE"})),
    "multiphysics_coupled_sim": ("operation", frozenset({
        "INSPECT_JOLT", "DOMAIN_PREVIEW", "INSPECT_FLOW", "INSPECT_RECIPE",
        "INSPECT_PIPELINE", "VALIDATE_PIPELINE", "PLAN_SIMULATION", "INSPECT_RESULT", "COMPARE_RESULTS",
    })),
    "fluid_liquid_sim": ("operation", frozenset({"INSPECT_APIC"})),
    "game_preflight_export": ("operation", frozenset({"PREFLIGHT_AUDIT"})),
    "arch_sun_study": ("operation", frozenset({"ANNUAL_SOLSTICE_AUDIT"})),
    "jewelry_preflight": ("operation", frozenset({"METAL_WEIGHT"})),
    "motion_prompt_timeline": ("operation", frozenset({"PLAN_INCREMENTAL"})),
    "char_pose_support": ("operation", frozenset({"POSE_OVERLAP_AUDIT"})),
    "sim_cache_manage": ("operation", frozenset({"INSPECT", "VERIFY"})),
    "gnm_head_studio": ("operation", frozenset({"PACK_STATUS", "LIST_SLIDERS", "INSPECT_HEAD"})),
    "char_foot_contact": ("operation", frozenset({"INSPECT"})),
    "hair_dynamics_sim": ("operation", frozenset({"INSPECT"})),
    "stylized_hair_panel": ("operation", frozenset({"INSPECT"})),
    "pose_library_ops": ("operation", frozenset({"LIST", "SEARCH_BANK", "INSPECT_POSE"})),
    "treegen_studio": ("operation", frozenset({"CATALOG"})),
    "print_prep_ops": ("operation", frozenset({"FASTENER_SPEC"})),
    "dcc_parity_tools": ("operation", frozenset({"CUTTER_LIST"})),
    "camera_studio_ops": ("operation", frozenset({"INSPECT", "MATCH_SOLVE", "RELIGHT_ESTIMATE"})),
    "render_queue_ops": ("operation", frozenset({"STATUS", "PREFLIGHT"})),
    "game_ready_pipeline": ("operation", frozenset({"INSPECT", "PLAN"})),
    "avatar_optimize_ops": ("operation", frozenset({"ANALYZE", "DETECT_HIDDEN", "PLAN_ATLAS"})),
    "audio_spectrum_ops": ("operation", frozenset({"INSPECT", "ANALYZE"})),
    "motion_path_ops": ("operation", frozenset({"SAMPLE_PATH"})),
    "product_viz_ops": ("operation", frozenset({"LIST_TEMPLATES", "INSPECT"})),
    "material_manager_ops": ("operation", frozenset({"LIST", "FIND_DUPLICATES"})),
    "photo_peel_ops": ("operation", frozenset({"LIST_SWATCHES", "SEGMENT_SURFACES", "PLAN_ATLAS", "AI_ENHANCE_STATUS"})),
    "mocap_studio_ops": ("operation", frozenset({"HELP", "STATUS"})),
    "vfx_matchmove_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE"})),
    "bake_skew_cage_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE", "MATCH_BY_NAME", "BAKE_PREVIEW"})),
    "cad_sketcher_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE"})),
    "vehicle_mech_rig_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE", "VALIDATE_ENGINE"})),
    "vram_relink_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE", "LIGHT_AUDIT", "AUDIT_DEPS", "VERIFY_BUNDLE"})),
    "botanical_growth_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE"})),
    "roads_facades_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE"})),
    "storyboard_previs_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE"})),
    "lidar_scan_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE"})),
    "lookdev_turntable_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE", "PROBE"})),
    "shader_translate_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE", "TRANSLATE"})),
    "gsplat_studio_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE"})),
    "puppet_25d_ops": ("operation", frozenset({"INSPECT"})),
    "rig_anim_studio_ops": ("operation", frozenset({"INSPECT", "SECONDARY_CHAIN_INSPECT"})),
    "gsplat_rig_ops": ("operation", frozenset({"INSPECT"})),
    "weathering_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE"})),
    "motion_ref_deck_ops": ("operation", frozenset({"INSPECT"})),
    "cornea_eye_ops": ("operation", frozenset({"INSPECT", "DETECT"})),
    "twist_corrective_ops": ("operation", frozenset({"INSPECT", "DIAGNOSE", "PLAN", "VALIDATE_DEFORM"})),
    "vrm_studio_ops": ("operation", frozenset({"INSPECT", "VALIDATE"})),
    "painterly_foliage_ops": ("operation", frozenset({"INSPECT"})),
    "body_jiggle_ops": ("operation", frozenset({"INSPECT", "TEST_BOUNCE"})),
    "blend_compact_ops": ("operation", frozenset({"ANALYZE", "VERIFY_ANGELO"})),
    "cad_bim_remodel_ops": ("operation", frozenset({"DIAGNOSE"})),
    "subd_cage_ops": ("operation", frozenset({"AUDIT"})),
    "vfx_shot_ops": ("operation", frozenset({"HELP", "INSPECT", "AUDIT_COLOR", "SOLVE_LENS_GRID", "VERIFY_STMAP_ROUNDTRIP", "VALIDATE_AOVS", "PREFLIGHT_VFX_QUEUE"})),
    "crowd_studio_ops": ("operation", frozenset({"INSPECT"})),
    "painterly_studio_ops": ("operation", frozenset({"INSPECT", "ESTIMATE"})),
}


def _unwrap_schema(spec):
    if isinstance(spec, dict) and "oneOf" in spec:
        for opt in spec["oneOf"]:
            if isinstance(opt, dict) and opt.get("type") != "null":
                return opt
    return spec if isinstance(spec, dict) else {}


def _primary_object_schema(schema):
    """Return the main object schema for either a plain object schema or a top-level oneOf union."""
    if not isinstance(schema, dict):
        return {}
    if "properties" in schema:
        return schema
    if "oneOf" in schema and isinstance(schema["oneOf"], list):
        for variant in schema["oneOf"]:
            if isinstance(variant, dict) and "properties" in variant:
                return variant
    return schema


def _pick_number(sp, is_int=False):
    lo, hi = sp.get("minimum"), sp.get("maximum")
    if lo is not None and hi is not None:
        if lo <= 1 <= hi:
            val = 1 if is_int else 1.0
        elif lo > 0:
            val = lo
        elif hi < 0:
            val = hi
        else:
            val = (lo + hi) / 2.0
    elif lo is not None:
        val = max(lo, 1) if lo <= 1 else lo
    elif hi is not None:
        val = min(hi, 1) if hi >= 1 else hi
    else:
        val = 1 if is_int else 1.0
    return int(val) if is_int else float(val)


def _synthesize_string(sp, field_name=""):
    pat = sp.get("pattern") or ""
    low_name = str(field_name or "").lower()
    if "dat:" in pat:
        return "dat:" + "0" * 32 + ":ACTION:1"
    if "[a-f0-9]{64}" in pat:
        return "0" * 64
    if pat.startswith("^(?:mesh|curve|armature"):
        return "object.shade_smooth"
    if pat.startswith("^(?:\\$[A-Za-z]") or "scn:" in pat:
        return SAMPLE_REF_HANDLE
    if pat == r"^[A-Za-z][A-Za-z0-9_]{0,31}$" or low_name == "alias":
        return "item_1"
    if pat == r"^[A-Z][A-Z0-9_]{1,31}$":
        return "CUSTOM_TYPE"
    if "path" in low_name or "file" in low_name:
        return "/tmp/example.blend"
    if "dir" in low_name:
        return "/tmp/angelo_out"
    if "handle" in low_name or low_name in {
        "source", "target", "armature", "body_object", "surface", "cutter", "reference", "parent", "operand",
    }:
        return SAMPLE_REF_HANDLE
    min_len = max(1, int(sp.get("minLength", 1)))
    max_len = int(sp.get("maxLength", 64))
    base = (field_name or "value").replace("-", "_")
    if len(base) < min_len:
        base = (base + "_example")[:max(min_len, 8)]
    return base[:max_len]


def _synthesize_value(raw_spec, field_name="", depth=0):
    if depth > 4 or not isinstance(raw_spec, dict):
        return "example"
    if "const" in raw_spec:
        return copy.deepcopy(raw_spec["const"])
    sp = _unwrap_schema(raw_spec)
    if "const" in sp:
        return copy.deepcopy(sp["const"])
    if "enum" in sp and sp["enum"]:
        return copy.deepcopy(sp["enum"][0])
    if "default" in raw_spec and raw_spec["default"] is not None:
        dv = raw_spec["default"]
        min_items = int(sp.get("minItems", 0)) if sp.get("type") == "array" else 0
        min_len = int(sp.get("minLength", 0)) if sp.get("type") == "string" else 0
        if not (isinstance(dv, list) and len(dv) < min_items) and not (isinstance(dv, str) and len(dv) < min_len):
            return copy.deepcopy(dv)
    t = sp.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), t[0] if t else "string")
    if t == "integer":
        return _pick_number(sp, is_int=True)
    if t == "number":
        return _pick_number(sp, is_int=False)
    if t == "boolean":
        return True
    if t == "array":
        min_items = max(1, int(sp.get("minItems", 1)))
        item_sp = sp.get("items") or {"type": "number"}
        unique = bool(sp.get("uniqueItems"))
        items = []
        for idx in range(min_items):
            if unique and isinstance(item_sp, dict):
                iu = _unwrap_schema(item_sp)
                if "enum" in iu and idx < len(iu["enum"]):
                    items.append(copy.deepcopy(iu["enum"][idx]))
                    continue
                if iu.get("type") == "integer":
                    items.append(int(iu.get("minimum", 0)) + idx)
                    continue
                if iu.get("type") == "string":
                    pat = iu.get("pattern") or ""
                    if "scn:" in pat or "^(?:\\$[A-Za-z]" in pat:
                        items.append(f"scn:{'0' * 32}:{idx + 3}")
                        continue
            items.append(_synthesize_value(item_sp, field_name=field_name, depth=depth + 1))
        return items
    if t == "object":
        props = sp.get("properties") or {}
        req = list(sp.get("required") or ())
        out_obj = {rk: _synthesize_value(props[rk], field_name=rk, depth=depth + 1) for rk in req if rk in props}
        if not out_obj and sp.get("minProperties", 0) > 0 and props:
            first_k = next(iter(props))
            out_obj[first_k] = _synthesize_value(props[first_k], field_name=first_k, depth=depth + 1)
        return out_obj
    return _synthesize_string(sp, field_name=field_name)


def _compact_param_summary(schema):
    """Build compact parameter map and synthesized minimal required parameters."""
    obj_sc = _primary_object_schema(schema)
    props = obj_sc.get("properties", {}) if isinstance(obj_sc, dict) else {}
    req = set(obj_sc.get("required", ())) if isinstance(obj_sc, dict) else set()
    variant_tags = {}
    if isinstance(schema, dict) and "oneOf" in schema and isinstance(schema["oneOf"], list):
        for var in schema["oneOf"]:
            vprops = var.get("properties") if isinstance(var, dict) else None
            if isinstance(vprops, dict):
                for pk, pv in vprops.items():
                    if isinstance(pv, dict) and "const" in pv:
                        variant_tags.setdefault(pk, []).append(pv["const"])
    params_out = {}
    example = {}
    for k, raw_spec in props.items():
        sp = _unwrap_schema(raw_spec)
        t = sp.get("type", "any")
        entry = {"type": t}
        if k in req:
            entry["required"] = True
        if k in variant_tags and len(variant_tags[k]) > 1:
            entry["type"] = "string"
            entry["enum"] = list(dict.fromkeys(variant_tags[k]))
            if k in req:
                example[k] = entry["enum"][0]
        elif "const" in sp:
            entry["const"] = sp["const"]
            if k in req:
                example[k] = copy.deepcopy(sp["const"])
        elif "enum" in sp:
            entry["enum"] = list(sp["enum"])
            if k in req:
                example[k] = copy.deepcopy(sp["enum"][0])
        elif "default" in raw_spec:
            entry["default"] = copy.deepcopy(raw_spec["default"])
            if k in req:
                example[k] = _synthesize_value(raw_spec, field_name=k)
        elif k in req:
            example[k] = _synthesize_value(raw_spec, field_name=k)
        if "minimum" in sp and "maximum" in sp:
            entry["range"] = [sp["minimum"], sp["maximum"]]
        if t == "object" and isinstance(sp.get("properties"), dict) and sp["properties"]:
            entry["fields"] = sorted(sp["properties"].keys())
        params_out[k] = entry
    return params_out, example


_QUERY_SUBOP_EXAMPLES = (
    ("garment_procedural_shell", ("yarn", "weave", "woven", "warp", "weft", "knit", "fiber", "fuzz"),
     lambda q: (
         {"operation": "YARN_WEAVE_REMOVE"} if "remove" in q
         else ({"operation": "YARN_WEAVE_INSPECT"} if "inspect" in q
               else {"operation": "YARN_WEAVE_ADD", "weave_pattern": "TWILL_2_2", "coverage": "ROI_PATCH", "hem_stripes": 2, "fuzz_density": 0.25, "render_mode": "CURVES"})
     )),
    ("garment_procedural_shell", ("multi", "tier", "idol", "petticoat", "bell", "多层"),
     lambda _q: {
         "operation": "MULTI_TIER_SKIRT", "body_object": SAMPLE_REF_HANDLE,
         "tier_preset": "IDOL_4_TIER", "pleat_count": 12, "tier_radial_gap_mm": 8.0,
     }),
    ("garment_procedural_shell", ("tack", "trim tack", "trim_tack"),
     lambda q: (
         {"operation": "TRIM_TACK_REMOVE", "tack_id": "tack_1"} if "remove" in q
         else {"operation": "TRIM_TACK_ADD", "tack_id": "tack_1", "tack_kind": "BUTTON", "tack_anchor_tri": 0}
     )),
    ("garment_procedural_shell", ("trim", "ribbon", "bow", "cord", "braid", "epaulette", "fringe", "lace", "ruffle", "star", "ornament", "haberdashery", "リボン", "フリル"),
     lambda q: (
         {"operation": "COSTUME_TRIM_REMOVE"} if "remove" in q
         else ({"operation": "COSTUME_TRIM_INSPECT"} if "inspect" in q
               else {"operation": "COSTUME_TRIM_ADD", "trim_kind": "RIBBON_BOW", "trim_zone": "CHEST_CENTER", "alias": "chest_bow"})
     )),
    ("garment_trim_shade", ("trim", "ribbon", "bow", "cord", "epaulette", "lace", "ruffle", "star", "haberdashery", "リボン"),
     lambda _q: {
         "fabric_preset": "COTTON_POPLIN", "costume_trim": "RIBBON_BOW", "costume_trim_zone": "CHEST_CENTER",
     }),
    ("deformable_physics_sim", ("sweep", "variant", "grid"),
     lambda q: (
         {"operation": "APPLY_SWEEP_VARIANT", "variant_index": 0} if "apply" in q
         else ({"operation": "CLEAR_SWEEP"} if "clear" in q
               else ({"operation": "INSPECT_SWEEP"} if "inspect" in q
                     else {"operation": "PARAM_SWEEP", "solver_mode": "IPC_EXACT", "frames": 8, "sweep_stiffness": [0.4, 1.0, 2.5], "sweep_fold_memory": [0.15, 0.8], "spawn_grid": True}))
     )),
    ("garment_pattern_create", ("multi", "tier", "idol", "petticoat", "gothic", "peplum", "bell", "多层", "百褶"),
     lambda _q: {
         "body_object": SAMPLE_REF_HANDLE, "alias": "idol_skirt", "block": "PLEATED_SKIRT",
         "tier_preset": "IDOL_4_TIER", "pleat_count": 12, "tier_radial_gap_mm": 8.0,
     }),
    ("garment_pattern_create", ("pleat", "knife", "box", "accordion", "skirt"),
     lambda _q: {
         "body_object": SAMPLE_REF_HANDLE, "alias": "skirt", "block": "PLEATED_SKIRT",
         "pleat_count": 12, "pleat_style": "KNIFE", "pleat_depth_ratio": 0.7,
     }),
    ("anime_eye_kit", ("curve", "lash", "brow", "pupil", "star", "heart", "diamond", "idol", "traced", "星", "瞳", "ハート"),
     lambda _q: {
         "face_curve_preset": "IDOL_STAR", "pupil_shape": "STAR", "name_prefix": "Idol_Eyes",
     }),
    ("char_measure", ("cross", "section", "slice", "profile", "mm", "millimeter", "fat", "coupled"),
     lambda _q: {"include_cross_sections": True, "cross_section_rings": 48}),
    ("char_proportion_sculpt", ("fat", "coupled", "recipe", "cross", "section", "slice", "cascade", "skirt", "hair"),
     lambda _q: {"body_fat": 0.4, "skirt_length_scale": 1.15, "hair_length_scale": 1.2, "save_recipe": True}),
    ("rig_anim_studio_ops", ("secondary", "skirt", "ribbon", "coat", "ponytail", "spring", "thigh", "collider", "kawaii", "physbone", "スカート", "치마", "裙"),
     lambda q: (
         {"operation": "SECONDARY_CHAIN_REMOVE", "armature": SAMPLE_REF_HANDLE, "target_mesh": SAMPLE_REF_HANDLE} if "remove" in q
         else ({"operation": "SECONDARY_CHAIN_INSPECT", "armature": SAMPLE_REF_HANDLE, "target_mesh": SAMPLE_REF_HANDLE} if "inspect" in q
               else {"operation": "SECONDARY_CHAIN_BUILD", "target_mesh": SAMPLE_REF_HANDLE, "armature": SAMPLE_REF_HANDLE, "chain_layout": "RADIAL_SKIRT", "chain_count": 8, "segments_per_chain": 4, "spring_preset": "BOUNCY_IDOL", "add_colliders": True})
     )),
    # v4.1.0 Tailor Craft, Finished View, Two-Way Airflow, Adaptive IPC & Unified Simulation Pipeline IR
    ("multiphysics_coupled_sim", ("pipeline", "plan", "result", "compare", "restore", "node", "airflow", "wind", "nozzle", "dryer", "fan", "swirl", "flow", "streamline", "recipe", "domain"),
     lambda q: (
         {"operation": "COMPARE_RESULTS"} if "compare" in q
         else ({"operation": "PLAN_SIMULATION"} if "plan" in q
               else ({"operation": "VALIDATE_PIPELINE"} if "validate" in q
                     else ({"operation": "INSPECT_RESULT"} if ("result" in q and "restore" not in q)
                           else ({"operation": "RESTORE_RESULT"} if ("restore" in q and "result" in q)
                                 else ({"operation": "PATCH_PIPELINE", "pipeline_patch": {"set_params": {"solve_ipc": {"frames": 24}}}} if "patch" in q
                                       else ({"operation": "INSPECT_PIPELINE"} if any(k in q for k in ("pipeline", "node"))
                                             else ({"operation": "DOMAIN_PREVIEW", "airflow": {"enabled": True, "preset": "HAIR_DRYER"}} if ("domain" in q or "preview" in q)
                                                   else ({"operation": "INSPECT_RECIPE", "airflow": {"enabled": True, "preset": "HAIR_DRYER"}} if "recipe" in q
                                                         else ({"operation": "CLEAR_FLOW_VIEW"} if ("clear" in q and "flow" in q)
                                                               else ({"operation": "INSPECT_FLOW"} if ("inspect" in q or "check" in q)
                                                                     else ({"operation": "BAKE_FLOW_VIEW", "airflow": {"enabled": True, "flow_view_mode": "STREAMLINES"}} if any(k in q for k in ("flow view", "flow_view", "streamline", "slice", "tracer"))
                                                                           else ({"operation": "SIMULATE", "cloth_objects": [SAMPLE_REF_HANDLE], "frames": 16, "airflow": {"enabled": True, "preset": "SPINNING_FAN", "two_way": True, "nozzles": [{"shape": "DISK", "velocity_mps": [0.0, 0.0, 7.5], "velocity_space": "LOCAL", "radius_m": 0.22, "swirl_rad_s": 8.0}]}} if any(k in q for k in ("swirl", "nozzle", "fan"))
                                                                                 else ({"operation": "CONFIGURE", "airflow": {"enabled": True, "preset": "WIND_TUNNEL"}} if "config" in q
                                                                                       else {"operation": "SIMULATE", "cloth_objects": [SAMPLE_REF_HANDLE], "frames": 16, "airflow": {"enabled": True, "preset": "HAIR_DRYER", "two_way": True}})))))))))))))
     )),
    ("garment_pattern_graph", ("seam", "suggest", "tailor", "ease", "allowance", "fold", "apply", "remove", "inspect"),
     lambda q: (
         {"operation": "TAILOR_INSPECT", "garment_object": SAMPLE_REF_HANDLE} if ("tailor" in q and "inspect" in q)
         else ({"operation": "REMOVE_SEAM", "garment_object": SAMPLE_REF_HANDLE, "seam_id": "seam_1"} if "remove" in q
               else ({"operation": "SUGGEST_SEAMS", "garment_object": SAMPLE_REF_HANDLE} if any(k in q for k in ("suggest", "match", "ease", "picker"))
                     else ({"operation": "APPLY_SEAM", "garment_object": SAMPLE_REF_HANDLE, "seam_id": "seam_1", "seam_pairs": [[0, 1]]} if "apply" in q
                           else ({"operation": "INSPECT", "garment_object": SAMPLE_REF_HANDLE} if "inspect" in q
                                 else {"operation": "ADD_SEAM", "garment_object": SAMPLE_REF_HANDLE, "seams": [{"id": "side_seam", "panel_a": "front", "edge_a": [0, 1], "panel_b": "back", "edge_b": [0, 1], "allowance_mode": "PRESSED_OPEN", "allowance_width_mm": 12.0}]}))))
     )),
    ("garment_procedural_shell", ("finished", "groove", "piping", "lining", "topstitch", "tack", "allowance", "tailor"),
     lambda q: (
         {"operation": "FINISHED_VIEW_INSPECT"} if ("finished" in q and "inspect" in q)
         else ({"operation": "FINISHED_VIEW_REMOVE"} if ("finished" in q and "remove" in q)
               else ({"operation": "TAILOR_INSPECT"} if ("tailor" in q and "inspect" in q)
                     else ({"operation": "TOPSTITCH_REMOVE", "topstitch_id": "topstitch_1"} if ("topstitch" in q and "remove" in q)
                           else ({"operation": "TOPSTITCH_ADD", "topstitch_id": "topstitch_1"} if "topstitch" in q
                                 else ({"operation": "TRIM_TACK_REMOVE", "tack_id": "tack_1"} if ("tack" in q and "remove" in q)
                                       else ({"operation": "TRIM_TACK_ADD", "tack_id": "tack_1", "tack_kind": "BUTTON", "tack_anchor_tri": 0} if "tack" in q
                                             else ({"operation": "SEAM_ALLOWANCE_SET", "seam_id": "default", "allowance_mode": "PRESSED_OPEN", "allowance_width_mm": 12.0} if "allowance" in q
                                                   else {"operation": "FINISHED_VIEW_BUILD", "fv_smoothness": 1, "fv_thickness_mm": 2.0, "fv_plies": 1, "fv_seam_lines": True})))))))
     )),
    ("deformable_physics_sim", ("refine", "coarse", "multipass", "adaptive", "fit", "slide", "waist", "hold", "start", "frame", "first", "layered", "airflow", "inspect"),
     lambda q: (
         {"operation": "CHECK_FIT_SLIDE", "body_object": SAMPLE_REF_HANDLE} if any(k in q for k in ("fit", "slide"))
         else ({"operation": "INSPECT_IPC"} if "inspect" in q
               else ({"operation": "RESTORE_COARSE_MESH"} if any(k in q for k in ("restore", "coarse"))
                     else ({"operation": "HOLD_WAIST", "body_object": SAMPLE_REF_HANDLE} if any(k in q for k in ("waist", "hold"))
                           else ({"operation": "BACK_TO_FIRST_START"} if "first" in q
                                 else ({"operation": "START_FROM_FRAME"} if any(k in q for k in ("start", "frame", "layered"))
                                       else ({"operation": "SIMULATE_TIMELINE", "solver_mode": "IPC_EXACT", "frames": 12, "airflow": {"enabled": True, "preset": "WIND_TUNNEL"}} if "airflow" in q
                                             else ({"operation": "SIMULATE_TIMELINE", "solver_mode": "IPC_EXACT", "frames": 12, "refine_passes": 2, "refine_max_increase": 2.0} if ("multipass" in q or "sim" in q)
                                                   else {"operation": "REFINE_SHELLS", "refine_max_increase": 2.0})))))))
     )),
)


def minimal_example_for_action(kind, schema=None, *, scene_kinds=None, create_kinds=None, query=""):
    """Return a valid, copy-pasteable minimal operation dict for ``kind`` (query-aware for sub-ops)."""
    if schema is None or scene_kinds is None or create_kinds is None:
        from . import agent_catalog_ux as ux
        all_schemas, _notes, all_scene = ux._collect_all_actions()
        if schema is None:
            schema = all_schemas.get(kind, {})
        if scene_kinds is None:
            scene_kinds = all_scene
        if create_kinds is None:
            create_kinds = ux._create_kinds()
    ex_params = None
    q_low = str(query or "").strip().lower()
    if q_low:
        for ex_kind, keywords, builder in _QUERY_SUBOP_EXAMPLES:
            if ex_kind == kind and any(kw in q_low for kw in keywords):
                ex_params = builder(q_low)
                break
    if ex_params is None:
        if kind in _MINIMAL_PARAM_OVERRIDES:
            ex_params = copy.deepcopy(_MINIMAL_PARAM_OVERRIDES[kind])
        else:
            _p_out, ex_params = _compact_param_summary(schema)
    target = None if kind in create_kinds else (SAMPLE_SCENE_HANDLE if kind in scene_kinds else SAMPLE_OBJECT_HANDLE)
    return {"kind": kind, "target": target, "parameters": ex_params}


def is_read_only_operation(operation):
    """Conservative, fail-closed check: True ONLY for pure read-only program operations."""
    if not isinstance(operation, dict):
        return False
    kind = operation.get("kind")
    if not isinstance(kind, str):
        return False
    params = operation.get("parameters") if isinstance(operation.get("parameters"), dict) else {}
    if kind in READ_ONLY_ALWAYS_KINDS:
        return True
    if kind == "scene_verify_snapshot":
        return not params.get("contact_sheet_path")
    if kind == "garment_pattern_graph" and str(params.get("operation") or "").upper() == "SNAPSHOT":
        return str(params.get("snapshot_mode") or "").upper() == "LIST"
    if kind == "garment_pattern_tools" and str(params.get("operation") or "").upper() == "DIAGNOSE_CLOTH":
        return not params.get("install_overlay")
    if kind == "jewelry_preflight":
        op_u = str(params.get("operation") or "").upper()
        if op_u == "PREFLIGHT_CHECK":
            return params.get("create_heatmap") is False
        if op_u == "SPEC_REPORT":
            return not params.get("output_dir")
    if kind == "gltf_conformance_check":
        return not bool(params.get("sanitize", False))
    if kind == "cornea_eye_ops":
        op_u = str(params.get("operation") or "").upper()
        if op_u in ("INSPECT", "DETECT"):
            return True
        return op_u == "EXPORT_RUNTIME" and bool(params.get("dry_run", False))
    if kind == "cad_bim_remodel_ops":
        op_u = str(params.get("operation") or "").upper()
        if op_u == "DIAGNOSE":
            return True
        return op_u == "INSPECT_REVISION_DIFF" and not bool(params.get("show_overlay", False))
    if kind == "mocap_studio_ops":
        op_u = str(params.get("operation") or "").upper()
        if op_u in ("HELP", "STATUS"):
            return True
        m_args = params.get("args") if isinstance(params.get("args"), dict) else {}
        if op_u == "JOB":
            return str(m_args.get("action") or "STATUS").upper() == "STATUS" and not bool(m_args.get("cancel", False))
        if op_u == "TRIANGULATE":
            return bool(m_args.get("diagnose", False))
        if op_u == "CLEAN":
            return str(m_args.get("mode") or "").upper() == "CHECK"
        if op_u == "CONTACTS":
            return str(m_args.get("mode") or "").upper() == "DETECT"
        if op_u == "LIVE":
            return str(m_args.get("action") or "STATUS").upper() == "STATUS"
        if op_u == "VCAM":
            return str(m_args.get("mode") or "STATUS").upper() == "STATUS"
        if op_u == "LAYER":
            return str(m_args.get("mode") or "").upper() == "LIST"
        return False
    if kind == "vfx_shot_ops":
        op_u = str(params.get("operation") or "").upper()
        if op_u == "MANAGE_LAYERS":
            return str(params.get("layer_action") or "").upper() == "LIST"
    from . import action_v410_registry as _v410
    if kind in _v410.V410_SCHEMAS:
        return _v410.is_v410_read_only(kind, params)
    rule = READ_ONLY_OP_VALUES.get(kind)
    if rule is not None:
        field, allowed_vals = rule
        val = params.get(field)
        return isinstance(val, str) and val.upper() in allowed_vals
    return False


def is_pure_catalog_program(arguments):
    """True iff ``arguments`` is a scene program consisting strictly of ``action_catalog_search`` ops."""
    if not isinstance(arguments, dict) or arguments.get("post_views") or arguments.get("post") or arguments.get("rollback"):
        return False
    ops = arguments.get("operations")
    return isinstance(ops, list) and bool(ops) and all(
        isinstance(op, dict) and op.get("kind") == "action_catalog_search" for op in ops
    )


def is_read_only_program(arguments):
    """True iff every operation in an ``angelo_scene_program`` is strictly read-only."""
    if not isinstance(arguments, dict) or arguments.get("post_views") or arguments.get("post") or arguments.get("rollback"):
        return False
    ops = arguments.get("operations")
    return isinstance(ops, list) and bool(ops) and all(is_read_only_operation(op) for op in ops)


def is_read_only_tool_call(name, arguments, read_only_tools):
    """True for declared read-only tools or strictly read-only ``angelo_scene_program`` calls."""
    return name in read_only_tools or (name == "angelo_scene_program" and is_read_only_program(arguments))


def _catalog_summary_pointer(res):
    """Tiny non-duplicating catalog pointer; full match payloads live in ``operation_results[0]['result']``."""
    return {
        "ok": bool(res.get("ok")), "total_actions": int(res.get("total_actions", 0)), "query": str(res.get("query", "")),
        "matches": [{"kind": m["kind"], "target_scope": m["target_scope"]} for m in (res.get("matches") or ())],
        "details_in": "operation_results[0].result",
    }


def run_pure_catalog_program(arguments, *, tool_context=None):
    """Execute an ``action_catalog_search``-only program in pure Python (no stage, approval, or Undo)."""
    from .agent_catalog_ux import search_action_catalog
    ops = arguments.get("operations") or []
    op_results = []
    for idx, op in enumerate(ops):
        p = op.get("parameters") if isinstance(op, dict) and isinstance(op.get("parameters"), dict) else {}
        try:
            lim = max(1, min(25, int(p.get("limit", 6))))
        except (TypeError, ValueError):
            lim = 6
        sc = str(p.get("scope") or "ACTION").strip().upper()
        res = search_action_catalog(
            query=p.get("query", ""), category=p.get("category"), limit=lim,
            compact=p.get("compact"), include_schema=bool(p.get("include_schema", False)),
            scope=sc, tool_context=(tool_context if sc == "TOOL" else None))
        op_results.append({"index": idx, "kind": "action_catalog_search", "result": res})
    out = {"success": True, "status": "completed", "read_only": True, "scene_changed": False, "operation_results": op_results}
    if len(op_results) == 1:
        r0 = op_results[0]["result"]
        if str(r0.get("scope") or "ACTION").upper() == "ACTION":
            out["catalog"] = _catalog_summary_pointer(r0)
    return out


from .agent_catalog_readonly import _ReadOnlySceneContext, execute_read_only_program  # noqa: E402, F401
