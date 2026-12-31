# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multilingual & natural-language catalog aliases for Angelo v4.1.0 Parametric Character tracks (NO_NUMPY_OK)."""

PARAM_CHAR_ALIASES = {
    # Track 1 — Coupled Character Parameter Graph & Millimeter Cross-Sections
    "coupled_character": ["char_proportion_sculpt", "char_measure", "garment_pattern_create", "rig_anim_studio_ops"],
    "coupled_recipe": ["char_proportion_sculpt", "char_measure"],
    "body_fat": ["char_proportion_sculpt", "char_measure"],
    "cross_section_table": ["char_measure", "char_proportion_sculpt"],
    "cross_sections_mm": ["char_measure", "char_proportion_sculpt"],
    "fit_body_slices": ["char_proportion_sculpt", "char_measure"],
    "body_slices": ["char_measure", "char_proportion_sculpt"],
    "millimeter_profile": ["char_measure", "char_proportion_sculpt"],
    "darboux": ["char_proportion_sculpt", "garment_procedural_shell", "anime_eye_kit"],
    # Track 2 — Art-Traced Parametric 2D Face Curves & Idol Pupils
    "face_curves": ["anime_eye_kit"],
    "face_curve_preset": ["anime_eye_kit"],
    "art_traced_face": ["anime_eye_kit"],
    "pupil_shape": ["anime_eye_kit"],
    "star_pupil": ["anime_eye_kit"],
    "heart_pupil": ["anime_eye_kit"],
    "diamond_pupil": ["anime_eye_kit"],
    "idol_star": ["anime_eye_kit"],
    "星形の瞳": ["anime_eye_kit"],
    "星瞳": ["anime_eye_kit"],
    "星星瞳": ["anime_eye_kit"],
    "ハート瞳": ["anime_eye_kit"],
    # Track 3 — Co-Parameterized Multi-Tier Pleated Skirts & Costume Trims
    "multitier_skirt": ["garment_pattern_create", "garment_procedural_shell"],
    "multi_tier_skirt": ["garment_pattern_create", "garment_procedural_shell"],
    "idol_skirt": ["garment_pattern_create", "garment_procedural_shell", "rig_anim_studio_ops"],
    "petticoat_tiers": ["garment_pattern_create", "garment_procedural_shell"],
    "tier_preset": ["garment_pattern_create", "garment_procedural_shell"],
    "多层百褶裙": ["garment_pattern_create", "garment_procedural_shell"],
    "百褶裙": ["garment_pattern_create", "garment_procedural_shell"],
    "costume_trim": ["garment_procedural_shell", "garment_trim_shade"],
    "haberdashery": ["garment_procedural_shell", "garment_trim_shade"],
    "ribbon_bow": ["garment_procedural_shell", "garment_trim_shade"],
    "braided_cord": ["garment_procedural_shell", "garment_trim_shade"],
    "epaulette_fringe": ["garment_procedural_shell", "garment_trim_shade"],
    "lace_ruffle": ["garment_procedural_shell", "garment_trim_shade"],
    "star_ornament": ["garment_procedural_shell", "garment_trim_shade"],
    "フリル": ["garment_procedural_shell", "garment_pattern_create"],
    "リボン": ["garment_procedural_shell", "garment_trim_shade"],
    # Track 4 — Radial Skirt, Coat-Tail, Ribbon & Ponytail Secondary Spring Chains
    "secondary_chains": ["rig_anim_studio_ops"],
    "secondary_motion": ["rig_anim_studio_ops", "body_jiggle_ops"],
    "skirt_bones": ["rig_anim_studio_ops"],
    "skirt_rig": ["rig_anim_studio_ops"],
    "radial_skirt_bones": ["rig_anim_studio_ops"],
    "skirt_spring_bones": ["rig_anim_studio_ops"],
    "coat_tail_bones": ["rig_anim_studio_ops"],
    "ribbon_bones": ["rig_anim_studio_ops"],
    "ponytail_bones": ["rig_anim_studio_ops"],
    "vrm_skirt": ["rig_anim_studio_ops", "vrm_studio_ops"],
    "thigh_colliders": ["rig_anim_studio_ops"],
    "kawaii_physics": ["rig_anim_studio_ops"],
    "スカートボーン": ["rig_anim_studio_ops"],
    "치마 뼈": ["rig_anim_studio_ops"],
    "치마": ["garment_pattern_create", "rig_anim_studio_ops"],
}

_TIER_ENUM = frozenset(("NONE", "IDOL_4_TIER", "PETTICOAT_2_TIER", "GOTHIC_3_TIER", "ASYMMETRIC_PEPLUM"))
_TRIM_ENUM = frozenset(("RIBBON_BOW", "BRAIDED_CORD", "EPAULETTE_FRINGE", "LACE_RUFFLE", "STAR_ORNAMENT"))
_ZONE_ENUM = frozenset((
    "CHEST_CENTER", "BACK_WAIST", "SHOULDERS", "CUFFS", "HEM", "COLLAR", "HAIR_SIDE", "HAIR_CROWN", "CUSTOM_POINT",
))

PARAM_CHAR_ERGONOMIC_ENUMS = {
    "garment_pattern_create": {"tier_preset": _TIER_ENUM},
    "garment_procedural_shell": {"tier_preset": _TIER_ENUM, "trim_kind": _TRIM_ENUM, "trim_zone": _ZONE_ENUM},
    "garment_trim_shade": {"costume_trim": _TRIM_ENUM | {"NONE"}, "costume_trim_zone": _ZONE_ENUM},
    "rig_anim_studio_ops": {
        "chain_layout": frozenset(("AUTO", "RADIAL_SKIRT", "COAT_TAIL", "RIBBON_TAILS", "HAIR_PONYTAIL")),
        "spring_preset": frozenset(("CRISP_PLEAT", "FLOWING_SILK", "HEAVY_COAT", "BOUNCY_IDOL")),
    },
}

PARAM_CHAR_RGBA_FIELDS = {
    "garment_procedural_shell": ("trim_color", "trim_secondary_color"),
    "garment_trim_shade": ("costume_trim_color",),
}
