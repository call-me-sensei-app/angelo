# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure identifier mapping from Angelo-native action kinds to Angelo UI menu/card paths (no bpy, no UI strings).

Every entry holds symbolic keys only; ``learn_routes`` maps each key to its ``n_`` constant so all human-visible text
stays inside ``UI_MODULES`` and is scanned and extracted by ``scripts/angelo/i18n/cli.py``.
"""

# Exact Angelo-native action kinds in ``ACTION_SCHEMAS``:
#   kind -> (title_key, path_keys, mode, param_fields, note_key)
ANGELO_EXACT = {
    # Stylized Hair Toolkit
    "stylized_hair_panel": (
        "hair_panel", ("plus", "model", "stylized_hair"), "OBJECT",
        ("preset", "side", "clearance_mm", "width", "length", "arch"), "hair_card",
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
    # Clothing Refit
    "cloth_refit_avatar": (
        "cloth_refit", ("plus", "rig", "cloth_refit"), "OBJECT",
        ("align_mode", "clearance_mm", "ease_mm", "transfer_weights", "max_bone_influences", "store_as_shape_key"),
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
        ("bangs", "back_style", "side_locks", "strand_count", "clearance_mm", "hair_color", "ahoge"), "anime_card",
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
    ("motion_", "ai_motion", ("plus", "rig", "ai_motion"), "OBJECT", "angelo_card"),
)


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


def param_fields(kind):
    spec = ANGELO_EXACT.get(kind)
    if spec is not None:
        return spec[3]
    wrapped = WRAPPED_ANGELO_UI.get(kind)
    if wrapped is not None:
        return wrapped[1]
    return ()
