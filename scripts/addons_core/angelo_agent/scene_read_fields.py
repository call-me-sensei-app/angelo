# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed semantic field allowlists; never generic RNA or custom properties."""


MODIFIER_FIELDS = {
    "BEVEL": ("width", "width_pct", "segments", "affect", "limit_method", "angle_limit", "offset_type", "use_clamp_overlap", "vertex_group",
              "edge_weight", "vertex_weight", "invert_vertex_group", "profile_type", "profile", "material", "loop_slide", "mark_seam",
              "mark_sharp", "harden_normals", "face_strength_mode", "miter_outer", "miter_inner", "spread", "vmesh_method"),
    "SUBSURF": ("levels", "render_levels", "subdivision_type", "quality", "uv_smooth", "boundary_smooth", "use_creases",
                "show_only_control_edges", "use_custom_normals", "use_limit_surface", "use_adaptive_subdivision", "adaptive_space",
                "adaptive_pixel_size", "adaptive_object_edge_length"),
    "MULTIRES": ("levels", "sculpt_levels", "render_levels", "total_levels", "uv_smooth", "boundary_smooth"),
    "MIRROR": ("use_axis", "use_bisect_axis", "use_bisect_flip_axis", "use_clip", "use_mirror_merge", "merge_threshold", "mirror_object",
               "use_mirror_vertex_groups", "use_mirror_u", "use_mirror_v", "use_mirror_udim", "mirror_offset_u", "mirror_offset_v", "offset_u", "offset_v", "bisect_threshold"),
    "SOLIDIFY": ("thickness", "offset", "use_even_offset", "use_quality_normals", "use_rim", "material_offset", "vertex_group",
                 "solidify_mode", "thickness_clamp", "use_thickness_angle_clamp", "thickness_vertex_group", "edge_crease_inner", "edge_crease_outer",
                 "edge_crease_rim", "material_offset_rim", "shell_vertex_group", "rim_vertex_group", "invert_vertex_group", "use_flat_faces",
                 "use_flip_normals", "use_rim_only", "nonmanifold_thickness_mode", "nonmanifold_boundary_mode", "nonmanifold_merge_threshold", "bevel_convex"),
    "ARRAY": ("fit_type", "count", "relative_offset_displace", "constant_offset_displace", "use_relative_offset", "use_constant_offset", "use_object_offset", "offset_object", "curve", "start_cap", "end_cap", "use_merge_vertices", "merge_threshold",
              "fit_length", "use_merge_vertices_cap", "offset_u", "offset_v"),
    "BOOLEAN": ("operation", "solver", "operand_type", "object", "collection", "double_threshold", "use_self", "use_hole_tolerant", "material_mode", "debug_options"),
    "ARMATURE": ("object", "use_vertex_groups", "use_bone_envelopes", "use_deform_preserve_volume", "vertex_group", "invert_vertex_group", "use_multi_modifier"),
    "SHRINKWRAP": ("target", "auxiliary_target", "wrap_method", "wrap_mode", "offset", "use_project_x", "use_project_y", "use_project_z", "use_negative_direction", "use_positive_direction", "vertex_group",
                   "cull_face", "project_limit", "subsurf_levels", "use_invert_cull", "invert_vertex_group"),
    "DECIMATE": ("decimate_type", "ratio", "iterations", "angle_limit", "use_collapse_triangulate", "use_symmetry", "symmetry_axis", "vertex_group",
                 "invert_vertex_group", "vertex_group_factor", "use_dissolve_boundaries", "delimit"),
    "DISPLACE": ("strength", "mid_level", "direction", "space", "vertex_group", "invert_vertex_group", "texture", "texture_coords",
                 "uv_layer", "texture_coords_object", "texture_coords_bone"),
    "SCREW": ("object", "steps", "render_steps", "iterations", "axis", "angle", "screw_offset", "merge_threshold", "use_normal_flip",
              "use_normal_calculate", "use_object_screw_offset", "use_merge_vertices", "use_smooth_shade", "use_stretch_u", "use_stretch_v"),
    "TRIANGULATE": ("quad_method", "ngon_method", "min_vertices", "keep_custom_normals"),
    "WELD": ("mode", "merge_threshold", "vertex_group", "invert_vertex_group", "loose_edges"),
    "REMESH": ("mode", "octree_depth", "scale", "threshold", "use_smooth_shade", "use_remove_disconnected", "voxel_size", "adaptivity",
               "sharpness"),
    "SMOOTH": ("factor", "iterations", "use_x", "use_y", "use_z", "vertex_group"),
    "LAPLACIANSMOOTH": ("iterations", "lambda_factor", "lambda_border", "use_x", "use_y", "use_z", "use_volume_preserve", "use_normalized", "vertex_group"),
    "CORRECTIVE_SMOOTH": ("factor", "iterations", "scale", "smooth_type", "rest_source", "use_only_smooth", "use_pin_boundary", "vertex_group"),
    "WEIGHTED_NORMAL": ("mode", "weight", "thresh", "keep_sharp", "use_face_influence", "vertex_group", "invert_vertex_group"),
    "NORMAL_EDIT": ("mode", "mix_mode", "mix_factor", "mix_limit", "target", "offset", "vertex_group"),
    "EDGE_SPLIT": ("split_angle", "use_edge_angle", "use_edge_sharp"),
    "CURVE": ("object", "deform_axis", "vertex_group", "invert_vertex_group"),
    "LATTICE": ("object", "strength", "vertex_group"),
    "MESH_DEFORM": ("object", "precision", "use_dynamic_bind", "vertex_group", "is_bound"),
    "SURFACE_DEFORM": ("target", "falloff", "strength", "vertex_group", "is_bound"),
    "NODES": ("node_group", "use_pin_to_last", "use_apply_on_spline", "bake_target"),
    "TENSION": ("rest_source", "shape_key", "rest_attribute", "attribute_name", "edge_attribute_name", "smooth_iterations"),
    "FLESH": ("collection", "strength", "collider_influence", "joint_bulge", "joint_tighten", "use_crease_contact", "contact_bulge", "bulge_radius",
              "softness", "vertex_group", "invert_vertex_group", "smooth_iterations",
              "show_expanded", "is_active", "use_pin_to_last", "use_apply_on_spline"),
}

# Every semantic field of these types is listed above, so their revisions are exact.
REVISION_MODIFIERS = frozenset({"BEVEL", "SUBSURF", "MIRROR", "SOLIDIFY", "ARRAY", "BOOLEAN", "ARMATURE", "TRIANGULATE", "WELD",
                                "DECIMATE", "WEIGHTED_NORMAL", "SHRINKWRAP", "DISPLACE", "SCREW", "CURVE", "REMESH", "FLESH"})

# These collection pointers read their members as bounded geometry dependencies.
MODIFIER_OBJECT_COLLECTIONS = {"FLESH": ("collection",), "BOOLEAN": ("collection",)}

CONSTRAINT_COMMON_FIELDS = ("owner_space", "target_space", "space_object", "space_subtarget", "influence", "mute", "enabled")
CONSTRAINT_TARGET_FIELDS = ("target", "subtarget")
CONSTRAINT_BONE_TARGET_FIELDS = CONSTRAINT_TARGET_FIELDS + ("head_tail", "use_bbone_shape")
CONSTRAINT_LIMIT_FIELDS = ("min_x", "max_x", "min_y", "max_y", "min_z", "max_z", "use_transform_limit")
CONSTRAINT_AXIS_LIMIT_FIELDS = ("use_min_x", "use_min_y", "use_min_z", "use_max_x", "use_max_y", "use_max_z")
# Every mutable semantic field on these native constraint types is covered.
# UI expansion/active and derived errors/validity are not evaluation inputs.
CONSTRAINT_TYPE_FIELDS = {
    "COPY_LOCATION": CONSTRAINT_BONE_TARGET_FIELDS + ("use_x", "use_y", "use_z", "invert_x", "invert_y", "invert_z", "use_offset"),
    "COPY_ROTATION": CONSTRAINT_TARGET_FIELDS + ("use_x", "use_y", "use_z", "invert_x", "invert_y", "invert_z", "euler_order", "mix_mode", "use_offset"),
    "COPY_SCALE": CONSTRAINT_TARGET_FIELDS + ("use_x", "use_y", "use_z", "power", "use_make_uniform", "use_offset", "use_add"),
    "COPY_TRANSFORMS": CONSTRAINT_BONE_TARGET_FIELDS + ("remove_target_shear", "mix_mode"),
    "LIMIT_LOCATION": CONSTRAINT_LIMIT_FIELDS + CONSTRAINT_AXIS_LIMIT_FIELDS,
    # use_swing_twist_y: the Swing Twist (Y) mode; is_twist_posing_limit: Limit While Posing's ownership mark.
    "LIMIT_ROTATION": CONSTRAINT_LIMIT_FIELDS + ("use_limit_x", "use_limit_y", "use_limit_z", "euler_order", "use_legacy_behavior",
                                                 "use_swing_twist_y", "is_twist_posing_limit"),
    "LIMIT_SCALE": CONSTRAINT_LIMIT_FIELDS + CONSTRAINT_AXIS_LIMIT_FIELDS,
    "TRACK_TO": CONSTRAINT_BONE_TARGET_FIELDS + ("track_axis", "up_axis", "use_target_z"),
    "DAMPED_TRACK": CONSTRAINT_BONE_TARGET_FIELDS + ("track_axis",),
    "CHILD_OF": CONSTRAINT_TARGET_FIELDS + ("use_location_x", "use_location_y", "use_location_z", "use_rotation_x", "use_rotation_y",
                                            "use_rotation_z", "use_scale_x", "use_scale_y", "use_scale_z", "set_inverse_pending", "inverse_matrix"),
    # Every field KinematicConstraint adds to Constraint (rna_constraint.cc): without them an IK rig, Angelo's own IK
    # controls included, had no exact revision, so no typed program could bind it.
    "IK": CONSTRAINT_TARGET_FIELDS + ("iterations", "pole_target", "pole_subtarget", "pole_angle", "weight", "orient_weight",
                                      "chain_count", "use_tail", "reference_axis", "use_location", "lock_location_x",
                                      "lock_location_y", "lock_location_z", "use_rotation", "lock_rotation_x", "lock_rotation_y",
                                      "lock_rotation_z", "use_stretch", "ik_type", "limit_mode", "distance"),
}

# Unsupported types still expose closed descriptive metadata, not an exact revision.
CONSTRAINT_FIELDS = ("target", "subtarget", "pole_target", "pole_subtarget", "space_object", "space_subtarget",
                      "owner_space", "target_space", "influence", "mute", "use_offset", "use_x", "use_y", "use_z",
                      "invert_x", "invert_y", "invert_z", "mix_mode", "chain_count", "pole_angle", "use_tail",
                      "use_stretch", "use_limit_x", "use_limit_y", "use_limit_z", "min_x", "max_x", "min_y", "max_y",
                      "min_z", "max_z", "head_tail", "track_axis", "up_axis", "inverse_matrix", "use_location_x", "use_location_y",
                      "use_location_z", "use_rotation_x", "use_rotation_y", "use_rotation_z", "use_scale_x", "use_scale_y", "use_scale_z",
                      "use_transform_limit", "use_make_uniform", "use_bbone_shape", "remove_target_shear", "euler_order", "use_target_z")

NODE_FIELDS = ("operation", "blend_type", "data_type", "distribution", "subsurface_method", "interpolation",
                "projection", "projection_blend", "extension", "attribute_name", "uv_map", "space", "vector_type",
                "convert_from", "convert_to", "clamp_type", "use_clamp", "clamp", "clamp_result", "clamp_factor",
                "interpolation_type",
                "use_alpha", "use_map_range", "invert", "normalize", "mode", "component", "domain", "factor_mode",
                "target", "is_active_output", "object", "from_instancer", "noise_dimensions", "noise_type")

TEXTURE_MAPPING_FIELDS = ("vector_type", "translation", "rotation", "scale", "min", "max", "use_min", "use_max",
                          "mapping_x", "mapping_y", "mapping_z", "mapping")
COLOR_MAPPING_FIELDS = ("use_color_ramp", "brightness", "contrast", "saturation", "blend_type", "blend_color", "blend_factor")

KNOWN_NODES = frozenset({"ShaderNodeBsdfPrincipled", "ShaderNodeOutputMaterial", "ShaderNodeMath", "ShaderNodeVectorMath",
                         "ShaderNodeMixRGB", "ShaderNodeMix", "ShaderNodeRGB", "ShaderNodeValue", "ShaderNodeTexCoord",
                         "ShaderNodeMapping", "ShaderNodeHueSaturation", "ShaderNodeInvert", "ShaderNodeSeparateRGB",
                         "ShaderNodeCombineRGB", "ShaderNodeSeparateXYZ", "ShaderNodeCombineXYZ", "ShaderNodeNormalMap",
                         "ShaderNodeBump", "ShaderNodeWavelength", "ShaderNodeFresnel", "ShaderNodeLayerWeight",
                         "ShaderNodeEmission", "ShaderNodeBackground", "ShaderNodeMixShader", "ShaderNodeAddShader",
                         "ShaderNodeGroup", "NodeReroute", "NodeGroupInput", "NodeGroupOutput", "ShaderNodeTexNoise",
                         "ShaderNodeOutputLight"})

KNOWN_CONSTRAINTS = frozenset(CONSTRAINT_TYPE_FIELDS)

# Camera/light object data: every writable semantic and display setting.
# Derived angle_x/angle_y/angle follow lens and sensor. Custom (OSL) camera
# paths, scripts and bytecode are never read: CUSTOM cameras and background
# images are revision limitations instead.
CAMERA_FIELDS = ("type", "lens", "lens_unit", "ortho_scale", "sensor_fit", "sensor_width", "sensor_height",
                 "clip_start", "clip_end", "shift_x", "shift_y", "panorama_type", "fisheye_fov", "fisheye_lens",
                 "latitude_min", "latitude_max", "longitude_min", "longitude_max", "fisheye_polynomial_k0",
                 "fisheye_polynomial_k1", "fisheye_polynomial_k2", "fisheye_polynomial_k3", "fisheye_polynomial_k4",
                 "central_cylindrical_range_u_min", "central_cylindrical_range_u_max", "central_cylindrical_range_v_min",
                 "central_cylindrical_range_v_max", "central_cylindrical_radius", "display_size", "passepartout_alpha",
                 "show_limits", "show_mist", "show_passepartout", "show_safe_areas", "show_safe_center", "show_name",
                 "show_sensor", "show_background_images", "composition_guide_color", "show_composition_center",
                 "show_composition_center_diagonal", "show_composition_thirds", "show_composition_golden",
                 "show_composition_golden_tria_a", "show_composition_golden_tria_b", "show_composition_harmony_tri_a",
                 "show_composition_harmony_tri_b")
CAMERA_DOF_FIELDS = ("use_dof", "focus_object", "focus_subtarget", "focus_distance", "aperture_fstop",
                     "aperture_blades", "aperture_rotation", "aperture_ratio", "use_autofocus", "autofocus_point",
                     "autofocus_rack_time")
CAMERA_STEREO_FIELDS = ("convergence_mode", "pivot", "interocular_distance", "convergence_distance",
                        "use_spherical_stereo", "use_pole_merge", "pole_merge_angle_from", "pole_merge_angle_to")
# Union across light subtypes; readers skip fields a subtype does not expose.
LIGHT_FIELDS = ("type", "color", "energy", "exposure", "normalize", "use_temperature", "temperature",
                "specular_factor", "diffuse_factor", "transmission_factor", "volume_factor", "use_custom_distance",
                "cutoff_distance", "use_shadow", "use_soft_falloff", "shadow_soft_size", "shadow_buffer_clip_start",
                "shadow_filter_radius", "shadow_maximum_resolution", "use_shadow_jitter", "shadow_jitter_overblur",
                "use_absolute_resolution", "angle", "shadow_cascade_max_distance", "shadow_cascade_count",
                "shadow_cascade_exponent", "shadow_cascade_fade", "spot_size", "spot_blend", "show_cone",
                "use_square", "shape", "size", "size_y", "spread")


def _safe_prop(owner, key):
    if owner is None:
        return None
    getter = getattr(owner, "get", None)
    if callable(getter):
        try:
            return getter(key)
        except Exception:  # noqa: BLE001
            return None
    return None


def _json_prop(owner, key):
    import json
    raw = _safe_prop(owner, key)
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return None
    return None


def v250_scene_summary(scene):
    """Compact read-only v2.5.0 scene inspection (Takes & Light Mixer); returns ``{}`` when absent (0 overhead)."""
    info = {}
    raw_takes = _safe_prop(scene, "angelo_takes_v1")
    if raw_takes:
        from . import takes_spec
        store = takes_spec.parse_store(raw_takes)
        if store["order"] or store["active_take"]:
            info["takes"] = {
                "active_take": store["active_take"],
                "takes": [{"name": name, "marked": bool(store["takes"][name].get("marked", True))}
                          for name in store["order"][:32]],
            }
    raw_mixer = _safe_prop(scene, "angelo_light_mixer_v1")
    if raw_mixer:
        from . import light_mixer_spec
        mixer = light_mixer_spec.parse_mixer_store(raw_mixer)
        groups = []
        for name in mixer["order"][:32]:
            ch = mixer["channels"].get(name)
            if not isinstance(ch, dict):
                continue
            ev = round(float(ch.get("ev", 0.0)), 4)
            groups.append({
                "group": name,
                "ev": ev,
                "gain": round(light_mixer_spec.ev_multiplier(ev), 4),
                "mute": bool(ch.get("muted", False)),
                "solo": bool(ch.get("solo", False)),
            })
        if groups:
            info["light_mixer"] = groups
    return info


def v250_object_markers(obj):
    """Compact read-only v2.5.0 per-object markers; returns ``{}`` when absent (0 overhead, zero file paths)."""
    if obj is None:
        return {}
    data = getattr(obj, "data", None)
    markers = {}
    pattern = _json_prop(data, "angelo_garment_pattern") or _json_prop(obj, "angelo_garment_pattern")
    if isinstance(pattern, dict) and pattern:
        compact = {k: pattern[k] for k in ("block", "fabric", "size", "source", "panel_count", "island_count")
                   if pattern.get(k) is not None}
        markers["garment_pattern"] = compact or True
    wrinkle = _json_prop(data, "angelo_wrinkle_pack_manifest") or _json_prop(obj, "angelo_wrinkle_pack_manifest")
    if isinstance(wrinkle, dict) and wrinkle:
        compact = {k: wrinkle[k] for k in ("target_mode", "uv_map", "resolution") if wrinkle.get(k) is not None}
        if isinstance(wrinkle.get("textures"), dict) and wrinkle["textures"]:
            compact["textures"] = sorted(str(k) for k in wrinkle["textures"])[:8]
        markers["wrinkle_pack"] = compact or True
    rbf = (_json_prop(data, "angelo_pose_rbf_table") or _json_prop(data, "angelo_rbf_poses")
           or _json_prop(obj, "angelo_rbf_poses"))
    if isinstance(rbf, list) and rbf:
        markers["pose_rbf_count"] = len(rbf)
    picker = _json_prop(data, "angelo_rig_picker_v1") or _json_prop(obj, "angelo_rig_picker_v1")
    if isinstance(picker, dict) and isinstance(picker.get("buttons"), list) and picker["buttons"]:
        markers["rig_picker_buttons"] = len(picker["buttons"])
    sim = _json_prop(data, "angelo_deformable_sim") or _json_prop(obj, "angelo_deformable_sim")
    if isinstance(sim, dict) and sim:
        compact = {k: sim[k] for k in ("role", "frames", "bake_mode", "compute_backend",
                                       "neural_weights_active", "tet_count") if sim.get(k) is not None}
        markers["deformable_sim"] = compact or True
    gobo = (_safe_prop(data, "angelo_gobo_pattern") or _safe_prop(obj, "angelo_gobo_pattern")
            or _safe_prop(data, "angelo_gobo") or _safe_prop(obj, "angelo_gobo"))
    if isinstance(gobo, str) and gobo.strip() and gobo.strip().upper() != "NONE":
        markers["gobo_pattern"] = gobo.strip()[:64]
    conform = _json_prop(data, "angelo_char_conform_v1") or _json_prop(obj, "angelo_char_conform_v1")
    if isinstance(conform, dict) and conform:
        compact = {k: conform[k] for k in ("mode", "region", "min_iou", "worst_p95_mm", "mean_surface_mm",
                                           "worst_region", "shape_keys_transferred", "rig_bones_refit",
                                           "write_as_shape_key")
                   if conform.get(k) is not None}
        markers["char_conform"] = compact or True
    rtx = _json_prop(data, "angelo_rig_transfer_v1") or _json_prop(obj, "angelo_rig_transfer_v1")
    if isinstance(rtx, dict) and rtx:
        compact = {k: rtx[k] for k in ("rig_name", "donor", "bone_count", "helper_bone_count",
                                       "shape_keys_transferred", "mean_wrap_mm", "override_count")
                   if rtx.get(k) is not None}
        markers["rig_transfer"] = compact or True
    return markers
