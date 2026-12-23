# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed scene-program schemas & registry hooks for Angelo v3.3.0 Hair Studio (stdlib-only, NO_NUMPY_OK)."""

from .action_schema_types import (
    NULLABLE_POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

from .hair_hm_spec import (
    HM_OPERATIONS,
    HM_SHADER_MODES,
    NORMAL_MODES,
    RING_BLENDS,
    RING_LAYER_PRESETS,
    RING_SHAPES,
    STRAND_FIX_ACTIONS,
)

COLORWAY_NAMES = (
    "RAINY_BLUE", "SAKURA_PINK", "SAGE_MINT", "MIDNIGHT_INDIGO",
    "WARM_CHESTNUT", "HONEY_BLONDE", "SILVER_LILAC", "CRIMSON_RUBY",
)
TEXTURE_STUDIO_OPS = ("BAKE", "SWITCH_COLORWAY", "BATCH_EXPORT")
TEXTURE_ADAPTERS = ("ANIME_HIGHLIGHT", "PRINCIPLED", "VRM_MTOON")
RIG_OPS = ("RIG", "TEST_SWAY", "RESTORE_SWAY")
SWAY_MOTIONS = ("SWAY", "HEAD_TURN", "ARM_RAISE")
REFIT_MODES = ("SHAPE_KEY", "APPLY")
RING_PRESET_NAMES = tuple(RING_LAYER_PRESETS.keys())

HAIR_ANALYZE_SCHEMA = obj({
    "head_object": NULLABLE_POINTER,
    "uv_name": nullable(text(63)),
})

HAIR_STRIP_UV_SCHEMA = obj({
    "head_object": NULLABLE_POINTER,
    "mode": enum(("STRIP", "STANDARD"), "STRIP"),
    "uv_name": text(63, default="UVMap_HairStrip"),
    "arc_length_weight": number(0.0, 1.0, 0.75),
    "padding_px": integer(2, 64, 8),
    "resolution": integer(256, 8192, 2048),
    "flip_v": boolean(False),
    "separate_accessories": boolean(True),
    "mark_seams": boolean(True),
    "activate_uv": boolean(True),
})

HAIR_OPTIMIZE_SCHEMA = obj({
    "head_object": NULLABLE_POINTER,
    "target_tris": nullable(integer(4, 250000)),
    "reduction_ratio": number(0.05, 0.90, 0.45),
    "max_centerline_err_frac": number(0.0005, 0.05, 0.005),
    "max_angle_deg": number(5.0, 65.0, 24.0),
    "duplicate": boolean(True),
})

HAIR_RHYTHM_SCHEMA = obj({
    "head_object": NULLABLE_POINTER,
    "width_var": number(0.0, 0.65, 0.22),
    "bend_var": number(0.0, 0.50, 0.18),
    "splay_var": number(0.0, 0.50, 0.14),
    "seed": integer(0, 65535, 42),
})

HAIR_TEXTURE_STUDIO_SCHEMA = obj({
    "operation": enum(TEXTURE_STUDIO_OPS, "BAKE"),
    "head_object": NULLABLE_POINTER,
    "slot_index": integer(0, 31, 0),
    "resolution": integer(256, 4096, 1024),
    "colorway": enum(COLORWAY_NAMES, "RAINY_BLUE"),
    "adapter": enum(TEXTURE_ADAPTERS, "ANIME_HIGHLIGHT"),
    "seed": integer(0, 65535, 7),
    "coarse_freq": number(4.0, 80.0, 22.0),
    "fine_freq": number(16.0, 256.0, 88.0),
    "contrast": number(0.0, 1.0, 0.28),
    "edge_ink": number(0.0, 0.75, 0.22),
    "relief": number(0.0, 1.0, 0.35),
    "ao_samples": integer(4, 32, 12),
    "shadow_floor": number(0.0, 0.92, 0.52),
    "crown_darken": number(0.0, 0.60, 0.18),
    "blush_strength": number(0.0, 0.75, 0.22),
    "angel_band_v": number(0.05, 0.95, 0.38),
    "angel_band_width": number(0.04, 0.45, 0.16),
    "base_sheen": number(0.0, 0.80, 0.18),
    "uv_name": nullable(text(63)),
    "export_dir": nullable(text(512)),
    "palette_variants": array(enum(COLORWAY_NAMES), 0, 8, []),
})

HAIR_PHYSICS_RIG_SCHEMA = obj({
    "operation": enum(RIG_OPS, "RIG"),
    "head_object": NULLABLE_POINTER,
    "target_armature": NULLABLE_POINTER,
    "head_bone": nullable(text(64)),
    "bone_budget": integer(4, 128, 24),
    "max_bones_per_chain": integer(2, 8, 5),
    "root_pin_v": number(0.02, 0.45, 0.14),
    "smooth_iters": integer(0, 6, 2),
    "motion": enum(SWAY_MOTIONS, "SWAY"),
    "frames": integer(4, 240, 24),
})

HAIR_REFIT_AVATAR_SCHEMA = obj({
    "target_head": NULLABLE_POINTER,
    "source_head": NULLABLE_POINTER,
    "mode": enum(REFIT_MODES, "SHAPE_KEY"),
    "clearance_mm": number(0.0, 25.0, 3.0),
    "preserve_thickness": boolean(True),
    "refit_armature": boolean(True),
})

HAIR_CUSTOM_SHAPEKEYS_SCHEMA = obj({
    "head_object": NULLABLE_POINTER,
    "keys": array(text(48), 0, 24, []),
    "intensity": number(0.2, 2.5, 1.0),
})

HAIR_HM_STUDIO_SCHEMA = obj({
    "operation": enum(HM_OPERATIONS, "GENERATE_ALL"),
    "head_object": NULLABLE_POINTER,
    "light_target": NULLABLE_POINTER,
    "slot_index": integer(0, 31, 0),
    "resolution": integer(256, 2048, 512),
    "normal_mode": enum(NORMAL_MODES, "HYBRID_ANIME"),
    "dome_mix": number(0.0, 1.0, 0.72),
    "strand_smooth": number(0.0, 1.0, 0.55),
    "tip_preserve": number(0.0, 1.0, 0.40),
    "fix_action": enum(STRAND_FIX_ACTIONS, "RECOMPUTE"),
    "fix_strength": number(0.0, 1.0, 0.75),
    "strand_ids": array(text(48), 0, 128, []),
    "shader_mode": enum(HM_SHADER_MODES, "EEVEE_HM_CEL"),
    "base_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "shadow_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "rim_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "ring_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "shadow_threshold": number(0.05, 0.95, 0.48),
    "shadow_softness": number(0.002, 0.50, 0.06),
    "hm_influence": number(0.0, 1.5, 0.68),
    "shadow_bias": number(0.10, 0.90, 0.50),
    "crevice_strength": number(0.0, 1.0, 0.42),
    "edge_shadow": number(0.0, 0.85, 0.30),
    "root_shadow": number(0.0, 0.85, 0.18),
    "comb_freq": number(4.0, 64.0, 18.0),
    "seed": integer(0, 65535, 7),
    "ring_preset": enum(RING_PRESET_NAMES, "DEFAULT"),
    "ring_layer": nullable(text(48)),
    "ring_shape": nullable(enum(RING_SHAPES)),
    "ring_blend": nullable(enum(RING_BLENDS)),
    "ring_visible": nullable(boolean(True)),
    "band_v": nullable(number(0.05, 0.95)),
    "thickness": nullable(number(0.02, 0.45)),
    "wave": nullable(number(0.0, 1.0)),
    "round_angle": nullable(number(0.0, 1.0)),
    "jagged": nullable(number(0.0, 1.0)),
    "sections": nullable(integer(2, 24)),
    "top_length": nullable(number(0.0, 1.0)),
    "bottom_length": nullable(number(0.0, 1.0)),
    "sharpness": nullable(number(0.0, 1.0)),
    "fade_top": nullable(number(0.0, 1.0)),
    "fade_bottom": nullable(number(0.0, 1.0)),
    "tip_taper": nullable(number(0.0, 1.0)),
    "intensity": nullable(number(0.0, 2.0)),
    "light_follow": nullable(number(0.0, 1.0)),
    "light_dir": nullable(array(number(-10.0, 10.0), 3, 3)),
    "create_light_gizmo": boolean(True),
    "uv_name": nullable(text(63)),
})

HAIR_V330_SCHEMAS = {
    "hair_analyze_strands": HAIR_ANALYZE_SCHEMA,
    "hair_strip_uv": HAIR_STRIP_UV_SCHEMA,
    "hair_optimize_strands": HAIR_OPTIMIZE_SCHEMA,
    "hair_rhythm_vary": HAIR_RHYTHM_SCHEMA,
    "hair_texture_studio": HAIR_TEXTURE_STUDIO_SCHEMA,
    "hair_physics_rig": HAIR_PHYSICS_RIG_SCHEMA,
    "hair_refit_avatar": HAIR_REFIT_AVATAR_SCHEMA,
    "hair_custom_shapekeys": HAIR_CUSTOM_SHAPEKEYS_SCHEMA,
    "hair_hm_studio": HAIR_HM_STUDIO_SCHEMA,
}

# All 9 verbs are object-targeted operations on a hair mesh (none are scene-only).
HAIR_V330_SCENE_KINDS = frozenset()

HAIR_V330_MUTATIONS = {
    "hair_analyze_strands": (),
    "hair_strip_uv": ("mesh",),
    "hair_optimize_strands": ("object", "mesh"),
    "hair_rhythm_vary": ("mesh",),
    "hair_texture_studio": ("mesh", "materials", "images", "node_groups"),
    "hair_physics_rig": ("object", "mesh", "modifiers", "armature"),
    "hair_refit_avatar": ("mesh", "armature"),
    "hair_custom_shapekeys": ("mesh",),
    "hair_hm_studio": ("object", "mesh", "materials", "images", "node_groups"),
}

HAIR_V330_GEOMETRY_KEEPS = frozenset(HAIR_V330_SCHEMAS)

HAIR_V330_NOTES = {
    "hair_analyze_strands": (
        "hair_analyze_strands: read-only canonical strand analysis (topology classification, root/tip direction, "
        "semantic regions bangs/side/back/twintail/crown/accessory, confidence score, and L/M/S rhythm uniformity lint)."
    ),
    "hair_strip_uv": (
        "hair_strip_uv: auto-seams thickened hair locks and rectifies quad strips and tapered tri-tip strands into "
        "vertical rectangular UV strips (STRIP) or proportional sheets (STANDARD) with mip-safe gutters and optional accessory UV split."
    ),
    "hair_optimize_strands": (
        "hair_optimize_strands: curvature-adaptive whole-ring hair decimation targeting target_tris or reduction_ratio "
        "while preserving roots, tips, sharp curls, and strip UVs. Duplicates by default to protect originals and shape keys."
    ),
    "hair_rhythm_vary": (
        "hair_rhythm_vary: applies deterministic Large/Medium/Small (大・中・小) width contrast, bend-height variation, "
        "and tip splay across hair regions while strictly pinning root rings."
    ),
    "hair_texture_studio": (
        "hair_texture_studio: v2 typed-channel hair texture studio (BAKE anisotropic fibers + tangent normal + toon-safe "
        "BVH AO/light/crown bake + front-only face warm blush + angel-ring spec mask; SWITCH_COLORWAY via gradient map "
        "with harmonized shadow RGB; BATCH_EXPORT PNG packs). Preserves angelo_hair_texture_v1 stacks untouched."
    ),
    "hair_physics_rig": (
        "hair_physics_rig: budget-aware hair bone chains, flip-free parallel-transport outward Bone Roll, root-pinned "
        "smooth normalized weights (<=4 influences), auto-fitted Head/Chest/Arm colliders, and reversible TEST_SWAY preview."
    ),
    "hair_refit_avatar": (
        "hair_refit_avatar: frame-preserving hair head-refit onto target_head (reconstructing cross-sections in transported "
        "local frames without flattening locks) in SHAPE_KEY or APPLY mode, refitting companion hair bones consistently."
    ),
    "hair_custom_shapekeys": (
        "hair_custom_shapekeys: auto-generates Basis-relative bangs, side-lock, twintail, and volume customization "
        "BlendShapes (Bangs_Long/Short/Wide/Narrow/Shift_L/R, SideL/R, Twintail, Hair_Volume) with pinned roots."
    ),
    "hair_hm_studio": (
        "hair_hm_studio: anime hair HM map & Live Ring studio (proxy-free custom hair normals, per-strand normal fix, "
        "multi-channel HM shadow/ring-shift/cavity map, multi-layer Live Ring presets & live edits, 3D light direction gizmo, "
        "and light-reactive EEVEE/Cycles cel shader unified with Hair Texture v1 color/HM layers and v2 colorways)."
    ),
}


def hair_v330_spec_rules():
    def _canon_tex(result, _raw):
        p = result["parameters"]
        if p.get("operation") == "BATCH_EXPORT" and not p.get("export_dir"):
            raise ValueError("hair_texture_studio BATCH_EXPORT requires export_dir")

    def _canon_refit(result, _raw):
        p = result["parameters"]
        if not p.get("target_head"):
            raise ValueError("hair_refit_avatar requires target_head")

    return {
        "hair_texture_studio": _canon_tex,
        "hair_refit_avatar": _canon_refit,
    }


def hair_v330_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    if kind not in HAIR_V330_SCHEMAS:
        return []
    refs = []
    for k in ("head_object", "target_armature", "target_head", "source_head", "light_target"):
        v = p.get(k)
        if isinstance(v, str) and v.strip():
            refs.append(v)
    return refs
