# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Typed schema, recipe hashing, parametric LOD math & .treegen parser for TreeGen Studio (NO_NUMPY_OK)."""

import hashlib
import json
import math
import re

from ...action_schema_types import (
    ALIAS,
    ANGLES,
    NULLABLE_POINTER,
    SCALE,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
    vector,
)

TREEGEN_RECIPE_KEY = "angelo_tree_recipe"
TREEGEN_TEX_HASH_KEY = "angelo_tree_tex_hash"
TREEGEN_GEO_HASH_KEY = "angelo_tree_geo_hash"
TREEGEN_ALIAS_KEY = "angelo_tree_alias"

TREEGEN_OPERATIONS = (
    "CATALOG",
    "GROW_PLANT",
    "EDIT_PLANT",
    "BAKE_LODS",
    "GROW_GROUND",
    "GENERATE_WATER",
    "IMPORT_TREEGEN",
)

SPECIES_KINDS = ("ALL", "tree", "shrub", "flower", "fern", "crop", "grass", "nature", "rock")

TREE_HABITS = (
    "natural",
    "sapling",
    "old",
    "windswept",
    "winter",
    "dead",
    "charred",
    "lightning",
    "storm",
    "snow",
    "moss",
    "pollarded",
    "pruned",
    "uprooted",
)

DETAIL_MODES = ("PROXY", "LOW", "SCENE", "BALANCED", "HERO", "CLOSEUP")
SHADER_MODES = ("PORTABLE", "STYLIZED")
GROUND_PRESETS = ("meadow", "lawn", "pasture", "tussock", "prairie", "sedge", "woodland", "alpine", "dirt")
TURF_QUALITIES = ("LIGHT", "BALANCED", "FINE")
SOIL_TYPES = ("loam", "sand", "clay", "gravel", "litter", "mud")
VALID_RESOLUTIONS = (0, 128, 256, 512, 1024, 2048)

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# Upstream numeric & text settings accepted by extern/treegen/src/recipe.cpp.
ALLOWED_NUM_SETTINGS = frozenset({
    "seed", "resolution", "barkResolution", "height", "radius", "lean", "bend", "spread", "lift",
    "twist", "droop", "curveRes", "ringRes", "trunkNoise", "trunkNoiseScale", "trunkSmooth",
    "flare", "surfaceRoots", "irregularity", "branches", "forks", "start", "tipRadius", "density",
    "stemCount", "stemThickness", "branchCount", "subBranches", "bladeCount", "bladeScale",
    "coastalExposure", "windAngle", "frondWidth", "frondArch", "unfurl", "planes", "arching",
    "leafSize", "variation", "veins", "spots", "leafWidth", "leafBend", "leafRibs", "leafTeeth",
    "leafLobes", "lobeDepth", "leafPairs", "pinnae", "leafFingers", "needleBundle", "needleRise",
    "scaleRows", "toothDepth", "asymmetry", "taper", "veinWidth", "whorlSize", "leafSpacing",
    "leafCurl", "leafTwist", "leafFold", "leafCup", "leafAge", "leafOpacity", "leafRoughness",
    "autumn", "undersideMix", "transmission", "organDensity", "organSize", "barkScale", "ridges",
    "weathering", "scars", "lichen", "roughness", "grooveScale", "grooveDepth", "grainLean",
    "peelLift", "peelAmount", "barkTransition", "twigSmooth", "width", "depth", "roundness",
    "fractures", "layers", "pores", "grain", "relief",
})

ALLOWED_TEXT_SETTINGS = frozenset({
    "detail", "heightMode", "habit", "variant", "shape", "leaf", "tips", "leafForm", "margin",
    "venation", "arrangement", "leafSource", "apex", "autumnColour", "underside", "organ",
    "organColour", "bark", "youngBark", "barkType", "barkSource", "pattern", "matrix", "mineral",
})

# Settings that affect ONLY geometry (not painted bark/leaf textures) on tree species.
GEOMETRY_ONLY_KEYS = frozenset({
    "seed", "height", "heightMode", "radius", "lean", "bend", "spread", "lift", "twist", "droop",
    "curveRes", "ringRes", "trunkNoise", "trunkNoiseScale", "trunkSmooth", "flare", "surfaceRoots",
    "irregularity", "branches", "forks", "start", "tipRadius", "density",
    "stemCount", "stemThickness", "branchCount", "subBranches", "bladeCount", "bladeScale",
    "coastalExposure",
    "windAngle", "frondWidth", "frondArch", "unfurl", "planes", "arching", "leafSize", "detail",
    "width", "depth", "roundness", "fractures",
})

_NUM_OVERRIDES_SCHEMA = {
    "type": "object",
    "properties": {},
    "required": [],
    "propertyNames": {"pattern": r"^[A-Za-z][A-Za-z0-9_]{0,31}$"},
    "additionalProperties": number(-1e6, 1e6),
    "maxProperties": 48,
}

_TEXT_OVERRIDES_SCHEMA = {
    "type": "object",
    "properties": {},
    "required": [],
    "propertyNames": {"pattern": r"^[A-Za-z][A-Za-z0-9_]{0,31}$"},
    "additionalProperties": text(64),
    "maxProperties": 24,
}

TREEGEN_STUDIO_SCHEMA = obj({
    "operation": enum(TREEGEN_OPERATIONS, "CATALOG"),
    "species": text(64, "English Oak"),
    "kind": enum(SPECIES_KINDS, "ALL"),
    "query": nullable(text(64)),
    "limit": integer(1, 200, 40),
    "object_name": nullable(text(64)),
    "alias": ALIAS,
    "target_object": nullable(text(64)),
    "location": nullable(vector()),
    "rotation": nullable(ANGLES),
    "rotation_deg": nullable(vector(limit=3600.0)),
    "scale": nullable(SCALE),
    "parent": NULLABLE_POINTER,
    "collection": nullable(text(64)),
    "instance_from": nullable(text(64)),
    "allow_instancing": boolean(True),
    "seed": nullable(integer(0, 1000000)),
    "height": nullable(number(0.05, 120.0)),
    "habit": nullable(enum(TREE_HABITS)),
    "detail": nullable(enum(DETAIL_MODES)),
    "resolution": nullable(integer(0, 2048)),
    "autumn": nullable(number(0.0, 1.0)),
    "branches": nullable(integer(1, 56)),
    "density": nullable(number(0.0, 1.8)),
    "leaf_size": nullable(number(0.04, 0.8)),
    "droop": nullable(number(0.0, 2.0)),
    "bend": nullable(number(0.0, 2.0)),
    "leaf_color": nullable(text(16)),
    "bark_color": nullable(text(16)),
    "num_settings": _NUM_OVERRIDES_SCHEMA,
    "text_settings": _TEXT_OVERRIDES_SCHEMA,
    "shader_mode": enum(SHADER_MODES, "PORTABLE"),
    "pbr_finish": boolean(True),
    "delight": number(0.0, 1.0, 1.0),
    "roughness_scale": number(0.1, 3.0, 1.0),
    "add_wind_flutter": boolean(False),
    "add_lods": boolean(False),
    "include_impostor": boolean(False),
    "impostor_grid": integer(2, 12, 6),
    "impostor_resolution": integer(128, 2048, 512),
    "add_to_palette": boolean(False),
    "save_asset": boolean(False),
    "surface_object": nullable(text(64)),
    "system_object": nullable(text(64)),
    "ground_preset": enum(GROUND_PRESETS, "meadow"),
    "turf_quality": enum(TURF_QUALITIES, "BALANCED"),
    "turf_round": boolean(True),
    "ground_metres": number(0.25, 64.0, 2.0),
    "ground_soil": nullable(enum(SOIL_TYPES)),
    "soil_wetness": number(0.0, 1.0, 0.0),
    "include_soil_plane": boolean(True),
    "water_metres": number(1.0, 256.0, 32.0),
    "water_wind": number(1.0, 30.0, 10.0),
    "water_direction_deg": number(-360.0, 360.0, 0.0),
    "water_choppiness": number(0.0, 2.0, 1.0),
    "water_subdivisions": integer(1, 256, 64),
    "recipe_path": nullable(text(512)),
}, required=("operation",))

TREEGEN_SCHEMAS = {"treegen_studio": TREEGEN_STUDIO_SCHEMA}
TREEGEN_SCENE_KINDS = {"treegen_studio"}
TREEGEN_MUTATIONS = {"treegen_studio": ("scene", "object", "mesh", "materials", "images", "modifiers")}
TREEGEN_NOTES = {
    "treegen_studio": (
        "treegen_studio: native MIT C++ botanical & nature generator (2,137 species + 9 ground turf/soil presets + "
        "ocean water PBR) with PROXY/LOW/SCENE/BALANCED/HERO/CLOSEUP detail tiers (SCENE default), inline placement "
        "(alias, location, rotation_deg, scale, parent, collection), shared prototype instancing (instance_from), "
        "Level-0 PBR materials, parametric LODs & Foliage Studio sync."
    ),
}
TREEGEN_GEOMETRY_KEEPS = {"treegen_studio"}


def clamp_power_of_two(value, *, allow_zero=True, low=128, high=2048):
    """Snap a requested texture resolution to 0 (if allowed) or nearest valid power of two in [low, high]."""
    val = int(value)
    if allow_zero and val <= 0:
        return 0
    val = max(int(low), min(int(high), val))
    p = int(low)
    best = p
    best_diff = abs(val - p)
    while p <= high:
        diff = abs(val - p)
        if diff < best_diff:
            best, best_diff = p, diff
        p <<= 1
    return best


def kind_to_foliage_group(kind):
    """Map TreeGen species kind to Foliage Studio's TREES / SHRUBS / GROUND hierarchy."""
    k = str(kind or "").strip().lower()
    if k == "tree":
        return "TREES"
    if k == "shrub":
        return "SHRUBS"
    return "GROUND"


def normalize_hex_color(value):
    """Return validated '#rrggbb' string or raise ValueError."""
    raw = str(value or "").strip()
    if not _HEX_RE.match(raw):
        raise ValueError(f"Expected #RRGGBB hex color, got {value!r}")
    return raw.lower()


def extract_recipe_settings(params):
    """Collect validated numeric & text recipe overrides from structured operation parameters."""
    nums = {}
    texts = {}
    for k, v in (params.get("num_settings") or {}).items():
        if k not in ALLOWED_NUM_SETTINGS:
            raise ValueError(f"Unsupported numeric TreeGen setting: {k!r}")
        fv = float(v)
        if not math.isfinite(fv):
            raise ValueError(f"Non-finite value for setting {k!r}")
        nums[k] = fv
    for k, v in (params.get("text_settings") or {}).items():
        if k not in ALLOWED_TEXT_SETTINGS:
            raise ValueError(f"Unsupported text TreeGen setting: {k!r}")
        texts[k] = str(v).strip()

    # Friendly top-level aliases override nested maps when explicitly provided.
    if params.get("seed") is not None:
        nums["seed"] = float(int(params["seed"]))
    if params.get("height") is not None:
        nums["height"] = float(params["height"])
    if params.get("autumn") is not None:
        nums["autumn"] = float(params["autumn"])
    if params.get("branches") is not None:
        nums["branches"] = float(int(params["branches"]))
    if params.get("density") is not None:
        nums["density"] = float(params["density"])
    if params.get("leaf_size") is not None:
        nums["leafSize"] = float(params["leaf_size"])
    if params.get("droop") is not None:
        nums["droop"] = float(params["droop"])
    if params.get("bend") is not None:
        nums["bend"] = float(params["bend"])
    if params.get("habit"):
        texts["habit"] = str(params["habit"]).strip().lower()
    if params.get("detail"):
        texts["detail"] = "closeup" if str(params["detail"]).upper() == "CLOSEUP" else "balanced"
    if params.get("leaf_color"):
        texts["leaf"] = normalize_hex_color(params["leaf_color"])
    if params.get("bark_color"):
        texts["bark"] = normalize_hex_color(params["bark_color"])
    if "resolution" in params and params["resolution"] is not None:
        nums["resolution"] = float(clamp_power_of_two(params["resolution"], allow_zero=True))
    return nums, texts


def compute_material_hash(species, resolution, num_settings, text_settings, *,
                          shader_mode="PORTABLE", pbr_finish=True, delight=1.0, roughness_scale=1.0):
    """Deterministic hash of every setting that affects painted bark/leaf textures (ignores geometry-only keys)."""
    mat_nums = {k: round(float(v), 6) for k, v in sorted((num_settings or {}).items())
                if k not in GEOMETRY_ONLY_KEYS and k != "resolution"}
    mat_texts = {k: str(v) for k, v in sorted((text_settings or {}).items())
                 if k not in GEOMETRY_ONLY_KEYS}
    payload = {
        "species": str(species),
        "resolution": int(resolution),
        "mat_nums": mat_nums,
        "mat_texts": mat_texts,
        "shader_mode": str(shader_mode).upper(),
        "pbr_finish": bool(pbr_finish),
        "delight": round(float(delight), 4),
        "roughness_scale": round(float(roughness_scale), 4),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def can_reuse_textures(prev_recipe, new_recipe, species_kind):
    """Return True when an edit on a tree only changed geometry keys and can grow with resolution=0."""
    if str(species_kind or "").lower() != "tree":
        return False
    if not isinstance(prev_recipe, dict) or not isinstance(new_recipe, dict):
        return False
    if prev_recipe.get("species") != new_recipe.get("species"):
        return False
    return bool(prev_recipe.get("tex_hash")) and prev_recipe.get("tex_hash") == new_recipe.get("tex_hash")


def lod_recipe_overrides(base_num, base_text, level):
    """Build parametric botanical LOD recipe overrides (level 1 = mid, level 2 = far) with resolution=0.

    Note: in upstream ``treegen-native``, ``curveRes`` and ``ringRes`` are multipliers in ``[0.25, 2.0]``
    (default ``1.0``), ``density`` is in ``[0.0, 1.8]``, and ``leafSize`` is physical leaf metres in ``[0.04, 0.8]``.
    """
    nums = dict(base_num or {})
    texts = dict(base_text or {})
    texts["detail"] = "balanced"
    nums["resolution"] = 0.0
    base_curve = float(nums.get("curveRes", 1.0))
    base_ring = float(nums.get("ringRes", 1.0))
    base_dens = float(nums.get("density", 1.0))
    if int(level) == 1:
        nums["curveRes"] = max(0.25, min(1.0, base_curve * 0.50))
        nums["ringRes"] = max(0.25, min(1.0, base_ring * 0.50))
        nums["density"] = max(0.08, base_dens * 0.45)
        if "leafSize" in nums:
            nums["leafSize"] = min(0.8, float(nums["leafSize"]) * 1.22)
        if "branches" in nums:
            nums["branches"] = max(2.0, round(float(nums["branches"]) * 0.72))
    else:
        nums["curveRes"] = max(0.25, min(0.50, base_curve * 0.25))
        nums["ringRes"] = max(0.25, min(0.50, base_ring * 0.25))
        nums["density"] = max(0.05, base_dens * 0.18)
        if "leafSize" in nums:
            nums["leafSize"] = min(0.8, float(nums["leafSize"]) * 1.45)
        if "branches" in nums:
            nums["branches"] = max(2.0, round(float(nums["branches"]) * 0.50))
    return nums, texts


def parse_treegen_recipe_json(raw_text):
    """Parse a web TreeGen Studio / ProcThreeTree .treegen JSON payload into native recipe settings."""
    if not isinstance(raw_text, str) or len(raw_text) > 1024 * 1024:
        raise ValueError("TreeGen recipe file is empty or exceeds 1 MiB limit")
    data = json.loads(raw_text)
    if not isinstance(data, dict):
        raise ValueError("TreeGen recipe JSON must be an object")
    # Support both flat ProcThreeTree recipes and wrapped {"recipe": {...}} / {"params": {...}} exports.
    body = data.get("recipe") if isinstance(data.get("recipe"), dict) else (
        data.get("params") if isinstance(data.get("params"), dict) else data
    )
    species = str(body.get("species") or data.get("species") or data.get("name") or "").strip()
    if not species:
        raise ValueError("TreeGen recipe JSON is missing a 'species' field")
    nums, texts = {}, {}
    for k, v in body.items():
        if k == "species" or v is None:
            continue
        if k in ALLOWED_NUM_SETTINGS and isinstance(v, (int, float)) and not isinstance(v, bool):
            fv = float(v)
            if math.isfinite(fv):
                nums[k] = fv
        elif k in ALLOWED_TEXT_SETTINGS and isinstance(v, str) and v.strip():
            texts[k] = v.strip()[:64]
    return {"species": species, "num_settings": nums, "text_settings": texts}
