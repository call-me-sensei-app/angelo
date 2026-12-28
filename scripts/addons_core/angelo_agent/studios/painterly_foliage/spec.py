# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema, constants, boolean/target resolvers & canonicalization for ``painterly_foliage_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
    vector,
)

MODIFIER_NAME = "ANGELO_PAINTERLY_FOLIAGE"
GN_TREE_PREFIX = "Angelo_Painterly_Foliage_GN"
GN_SOURCE_KIND = "painterly_foliage"
META_KEY = "angelo_painterly"
OWNED_MAT_KEY = "_angelo_pf_owned_mat"
SCHEMA_VERSION = "angelo-painterly-foliage/1"
MAX_CARDS_CEILING = 55000
CARD_VERTICES = 9
ATLAS_TILE_MUL = 3.999

PAINTERLY_FOLIAGE_OPS = (
    "INSPECT",
    "CREATE_TREE",
    "DRESS_PROXY",
    "RESTYLE_MESH",
    "SET_PARAMS",
    "BAKE_GAME_READY",
    "REMOVE",
)

TREE_PRESETS = (
    "BROADLEAF",
    "SAKURA",
    "PINE_TIERS",
    "CYPRESS",
    "BUSH",
    "CLOUD",
)

BRUSH_STYLES = (
    "GOUACHE_CLUSTER",
    "ANIME_CRISP",
    "SAKURA_BLOSSOM",
    "PINE_DAB",
    "CLOUD_PUFF",
    "CUSTOM",
)

PALETTE_PRESETS = (
    "SUMMER_MEADOW",
    "SPRING_SAKURA",
    "AUTUMN_MAPLE",
    "ALPINE_PINE",
    "GOLDEN_HOUR",
    "ANIME_CLOUD",
)

CARD_MODES = ("FANNED", "BILLBOARD")
LIVE_MODES = ("REALIZED", "INSTANCED")
SHADOW_SOURCES = ("PROXY", "CARDS", "BOTH")
NORMAL_SOURCES = ("LOBES", "HULL", "PROXY")
BACKFACE_MODES = ("DUPLICATE", "TWO_SIDED")
EXPORT_FORMATS = ("GLB", "FBX", "NONE")
ATLAS_RESOLUTIONS = (512, 1024, 2048)

_RGB = array(number(0.0, 1.0), 3, 3)
_CLEARABLE_TEXT = {"oneOf": [text(64), {"const": ""}, {"type": "null"}], "default": None}

PAINTERLY_FOLIAGE_SCHEMA = obj(
    {
        "operation": enum(PAINTERLY_FOLIAGE_OPS, "INSPECT"),
        # Target & reference objects
        "target_object": nullable(text(64)),
        "proxy_object": nullable(text(64)),
        "source_object": nullable(text(64)),
        "camera_object": _CLEARABLE_TEXT,
        "leaf_material": nullable(text(64)),
        # Naming, placement & seeding
        "name": nullable(text(64)),
        "alias": nullable(text(48)),
        "location": nullable(vector()),
        "preset": nullable(enum(TREE_PRESETS)),
        "seed": nullable(integer(0, 1000000)),
        "height_m": nullable(number(0.4, 40.0)),
        # Card scattering & shape (nullable so SET_PARAMS is partial-update)
        "card_density": nullable(number(0.5, 400.0)),
        "max_cards": nullable(integer(64, MAX_CARDS_CEILING)),
        "card_size_m": nullable(number(0.04, 3.0)),
        "scale_jitter": nullable(number(0.0, 0.85)),
        "roll_jitter": nullable(number(0.0, 1.0)),
        "cup": nullable(number(0.0, 0.5)),
        "fan_spread": nullable(number(0.0, 1.0)),
        "edge_fluff": nullable(number(0.0, 1.0)),
        "cluster_variation": nullable(number(0.0, 1.0)),
        "density_mask": _CLEARABLE_TEXT,
        # Look, brush & palette
        "brush_style": nullable(enum(BRUSH_STYLES)),
        "custom_alpha_path": nullable(text(512)),
        "atlas_resolution": nullable(integer(512, 2048)),
        "palette": nullable(enum(PALETTE_PRESETS)),
        "base_color": nullable(_RGB),
        "lit_color": nullable(_RGB),
        "mid_color": nullable(_RGB),
        "shadow_color": nullable(_RGB),
        "rim_color": nullable(_RGB),
        "bark_color": nullable(_RGB),
        "normal_blend": nullable(number(0.0, 1.0)),
        "hue_jitter": nullable(number(0.0, 0.25)),
        "value_jitter": nullable(number(0.0, 0.4)),
        "rim_strength": nullable(number(0.0, 3.0)),
        "shadow_density": nullable(number(0.0, 1.0)),
        # Wind animation
        "wind_strength": nullable(number(0.0, 2.0)),
        "wind_speed": nullable(number(0.0, 8.0)),
        # Modes & render tuning
        "card_mode": nullable(enum(CARD_MODES)),
        "live_mode": nullable(enum(LIVE_MODES)),
        "shadow_source": nullable(enum(SHADOW_SOURCES)),
        "normal_source": nullable(enum(NORMAL_SOURCES)),
        "tune_render": nullable(boolean(True)),
        "rebuild_gn": nullable(boolean(False)),
        # Bake & export options
        "lod_count": nullable(integer(1, 4)),
        "backface_mode": nullable(enum(BACKFACE_MODES)),
        "export_format": nullable(enum(EXPORT_FORMATS)),
        "output_dir": nullable(text(512)),
        "overwrite": nullable(boolean(False)),
        "in_place": nullable(boolean(False)),
        "add_to_foliage_palette": nullable(boolean(False)),
    },
    required=("operation",),
)

PAINTERLY_FOLIAGE_SCHEMAS = {"painterly_foliage_ops": PAINTERLY_FOLIAGE_SCHEMA}
PAINTERLY_FOLIAGE_SCENE_KINDS = {"painterly_foliage_ops"}
PAINTERLY_FOLIAGE_MUTATIONS = {
    "painterly_foliage_ops": ("scene", "object", "mesh", "materials", "images", "modifiers"),
}
PAINTERLY_FOLIAGE_GEOMETRY_KEEPS = frozenset()
PAINTERLY_FOLIAGE_NOTES = {
    "painterly_foliage_ops": (
        "Use for stylized anime/hand-painted painterly trees, bushes, canopies & clouds: builds asymmetric multi-lobe "
        "trees or dresses any proxy mesh with live Geometry Nodes overlapping brush-cutout leaf cards, smooth canopy "
        "custom-normal transfer (unified painterly light/shadow masses in EEVEE 5.3 NPR + Cycles Toon), procedural "
        "gouache/anime/sakura/pine/cloud brush atlases, wind sway, existing-tree restyling, and 1-click game-engine "
        "baking (baked split normals, MASK alpha, LOD0-LOD3, GLB/FBX) · Not for realistic PBR terrain painting -> "
        "foliage_studio or climbing vines -> botanical_growth_ops."
    ),
}

# Parameters that require rebuilding the procedural brush atlas when changed in SET_PARAMS.
ATLAS_TRIGGER_KEYS = frozenset({"brush_style", "custom_alpha_path", "atlas_resolution", "seed"})

# Parameters that update the shader material without rebuilding geometry.
SHADER_KEYS = frozenset({
    "palette", "base_color", "lit_color", "mid_color", "shadow_color", "rim_color", "bark_color",
    "hue_jitter", "value_jitter", "rim_strength", "shadow_density", "shadow_source",
    "brush_style", "custom_alpha_path", "atlas_resolution", "live_mode",
})

# Single source of truth for per-operation boolean defaults (survives nullable(boolean(...)) -> None canonicalization!).
_OP_BOOL_DEFAULTS = {
    ("CREATE_TREE", "tune_render"): True,
    ("CREATE_TREE", "add_to_foliage_palette"): False,
    ("DRESS_PROXY", "in_place"): True,
    ("DRESS_PROXY", "tune_render"): True,
    ("DRESS_PROXY", "add_to_foliage_palette"): False,
    ("RESTYLE_MESH", "in_place"): False,
    ("SET_PARAMS", "tune_render"): False,
    ("SET_PARAMS", "rebuild_gn"): False,
    ("BAKE_GAME_READY", "overwrite"): False,
}


def resolve_op_bool(op, params, key, fallback=False):
    """Resolve a nullable boolean parameter consistently across direct calls, staged preview, and live commit."""
    raw = params.get(key) if isinstance(params, dict) else None
    if raw is not None:
        return bool(raw)
    return bool(_OP_BOOL_DEFAULTS.get((str(op or "").upper(), key), fallback))


def resolve_op_target(op, params, envelope_target=None):
    """Single source of truth for target object name resolution & conflicting-reference detection."""
    op_u = str(op or "INSPECT").upper()
    env = envelope_target if (isinstance(envelope_target, str) and envelope_target.strip() and not envelope_target.startswith("scn:")) else None
    tgt = params.get("target_object")
    if op_u == "DRESS_PROXY":
        pref = params.get("proxy_object")
        if pref and tgt and pref != tgt:
            raise ValueError(f"DRESS_PROXY received conflicting proxy_object={pref!r} and target_object={tgt!r}")
        return pref or tgt or env
    if op_u == "RESTYLE_MESH":
        sref = params.get("source_object")
        if sref and tgt and sref != tgt:
            raise ValueError(f"RESTYLE_MESH received conflicting source_object={sref!r} and target_object={tgt!r}")
        return sref or tgt or env
    return tgt or env


def clamp_atlas_resolution(value, default=1024):
    """Snap requested atlas resolution to nearest valid square power of two in (512, 1024, 2048)."""
    if value is None:
        return int(default)
    iv = int(value)
    if iv <= 512:
        return 512
    if iv <= 1024:
        return 1024
    return 2048


def normalize_rgb(value, fallback):
    """Validate and clamp an RGB 3-tuple into [0, 1] floats."""
    if value is None:
        return tuple(float(c) for c in fallback[:3])
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        raise ValueError(f"Expected 3-element RGB sequence, got {value!r}")
    out = []
    for c in value[:3]:
        fc = float(c)
        if not (0.0 <= fc <= 1.0):
            raise ValueError(f"RGB component out of [0, 1]: {fc}")
        out.append(fc)
    return tuple(out)


def validate_operation_params(params, envelope_target=None):
    """Pure semantic validation for ``painterly_foliage_ops`` (raises ValueError on invalid combinations)."""
    if not isinstance(params, dict):
        raise ValueError("painterly_foliage_ops parameters must be a dict")
    op = str(params.get("operation") or "INSPECT").upper()
    if op not in PAINTERLY_FOLIAGE_OPS:
        raise ValueError(f"Unknown painterly_foliage_ops operation: {op!r}")
    resolved_ref = resolve_op_target(op, params, envelope_target=envelope_target)
    if op == "DRESS_PROXY" and not resolved_ref:
        raise ValueError("DRESS_PROXY requires proxy_object or target_object")
    if op == "RESTYLE_MESH" and not resolved_ref:
        raise ValueError("RESTYLE_MESH requires source_object or target_object")
    if op == "RESTYLE_MESH" and str(params.get("normal_source") or "").upper() == "PROXY" and not params.get("proxy_object"):
        raise ValueError("RESTYLE_MESH with normal_source='PROXY' requires proxy_object")
    if op in ("SET_PARAMS", "BAKE_GAME_READY", "REMOVE") and not resolved_ref:
        raise ValueError(f"{op} requires target_object")
    if params.get("brush_style") == "CUSTOM" and not params.get("custom_alpha_path") and op != "RESTYLE_MESH":
        raise ValueError("brush_style='CUSTOM' requires custom_alpha_path (unless RESTYLE_MESH preserves source alpha)")
    if op == "BAKE_GAME_READY":
        fmt = str(params.get("export_format") or "NONE").upper()
        if fmt != "NONE" and not params.get("output_dir"):
            raise ValueError(f"BAKE_GAME_READY with export_format={fmt!r} requires output_dir")
    return op


__all__ = (
    "ATLAS_RESOLUTIONS",
    "ATLAS_TILE_MUL",
    "ATLAS_TRIGGER_KEYS",
    "BACKFACE_MODES",
    "BRUSH_STYLES",
    "CARD_MODES",
    "CARD_VERTICES",
    "EXPORT_FORMATS",
    "GN_SOURCE_KIND",
    "GN_TREE_PREFIX",
    "LIVE_MODES",
    "MAX_CARDS_CEILING",
    "META_KEY",
    "MODIFIER_NAME",
    "NORMAL_SOURCES",
    "OWNED_MAT_KEY",
    "PAINTERLY_FOLIAGE_GEOMETRY_KEEPS",
    "PAINTERLY_FOLIAGE_MUTATIONS",
    "PAINTERLY_FOLIAGE_NOTES",
    "PAINTERLY_FOLIAGE_OPS",
    "PAINTERLY_FOLIAGE_SCENE_KINDS",
    "PAINTERLY_FOLIAGE_SCHEMA",
    "PAINTERLY_FOLIAGE_SCHEMAS",
    "PALETTE_PRESETS",
    "SCHEMA_VERSION",
    "SHADER_KEYS",
    "SHADOW_SOURCES",
    "TREE_PRESETS",
    "clamp_atlas_resolution",
    "normalize_rgb",
    "resolve_op_bool",
    "resolve_op_target",
    "validate_operation_params",
)
