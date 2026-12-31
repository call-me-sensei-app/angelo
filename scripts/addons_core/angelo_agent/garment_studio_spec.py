# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed pure-Python specs, tailored garment block catalog, schemas, and budgets for Garment Studio.

Imports NO ``bpy`` and NO ``numpy`` so bare system ``python3`` release gates, UI cards, and schema
registries stay dependency-free.
"""

from dataclasses import dataclass

from . import read_only
from .action_schema_types import (
    ALIAS,
    NULLABLE_POINTER,
    POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)
from .cloth_fabric_library import FABRIC_PRESETS, LAYER_ORDER_MAX, LAYER_ORDER_MIN
from .cloth_refit_spec import MAX_SIM_SUBSTEPS
from .garment_darts import SIZE_GRADING_PRESETS, SIZE_GRADING_TABLE  # noqa: F401
from .studios.yarn_tailoring.spec import PLEAT_STYLES
from .studios.parametric_character.spec import COSTUME_TRIM_KINDS, TIER_PRESETS, TRIM_ANCHOR_ZONES
from .ui_text import n_

DEFAULT_STUDIO_SIM_STEPS = 96

RGBA = lambda default: array(number(0.0, 1.0), 4, 4, default)  # noqa: E731

PATTERN_META_PROP = "angelo_garment_pattern"
UV_METRIC_NAME = "UVMap"
UV_PACKED_NAME = "UVMap_Packed"
ATTR_SEAM_AO = "angelo_seam_ao"
ATTR_PANEL_ID = "angelo_panel_id"
ATTR_FOLD_MASK = "angelo_fold_mask"
OUTLINE_WEIGHT_GROUP = "angelo_outline_w"

PHONE_TRI_BUDGET = 4500
MAX_PATTERN_QUADS = 28000

HARDWARE_MODES = ("NONE", "BUTTONS", "ZIPPER", "BUCKLES")
PANEL_BOUNDARY_GROUPS = ("angelo_hem", "angelo_cuff", "angelo_collar", "angelo_seam", "angelo_pleat")

STYLIZED_FOLD_MODES = ("SKETCH_CUT", "PHYSICS_PLANAR_FINISH", "BEVEL_SELECTED", "STACK_ONLY")
FOLD_STROKE_ROLES = ("PEAK", "VALLEY")
WEIGHTED_NORMAL_MOD_NAME = "Angelo_Fold_WeightedNormal"
SUBSURF_MOD_NAME = "Angelo_Fold_Subsurf"
FOLD_EDGE_ATTR = "angelo_stylized_fold_edge"
MAX_FOLD_STROKES = 24
MAX_FOLD_STROKE_POINTS = 64


@dataclass(frozen=True)
class GarmentBlockSpec:
    """Default drafting parameters for one parametric tailored garment block."""

    key: str
    label: str
    family: str            # UPPER, LOWER, FULL, ACCESSORY
    default_fabric: str
    default_layer: int
    default_ease_mm: float
    has_sleeves: bool
    is_open_front: bool
    has_collar: bool
    default_pleats: int
    hem_ratio: float       # Relative body-height bottom edge (e.g. 0.56 = low hip, 0.36 = mid thigh)
    top_ratio: float       # Relative body-height top edge (e.g. 0.82 = collarbone, 0.62 = waist)


_RAW_BLOCKS = (
    GarmentBlockSpec(
        "OVERSIZED_TEE", n_("Oversized Tee"), "UPPER", "COTTON_JERSEY", 1, 22.0,
        True, False, False, 0, 0.50, 0.81,
    ),
    GarmentBlockSpec(
        "FITTED_TEE", n_("Fitted Tee"), "UPPER", "COTTON_JERSEY", 1, 6.0,
        True, False, False, 0, 0.56, 0.81,
    ),
    GarmentBlockSpec(
        "COLLARED_SHIRT", n_("Collared Shirt"), "UPPER", "COTTON_POPLIN", 1, 10.0,
        True, False, True, 0, 0.54, 0.82,
    ),
    GarmentBlockSpec(
        "HOODIE", n_("Structured Hoodie"), "UPPER", "COTTON_FLEECE", 2, 24.0,
        True, False, True, 0, 0.50, 0.82,
    ),
    GarmentBlockSpec(
        "TAILORED_BLAZER", n_("Tailored Open Blazer"), "UPPER", "WOOL_GABARDINE", 3, 18.0,
        True, True, True, 0, 0.48, 0.82,
    ),
    GarmentBlockSpec(
        "KIMONO_JACKET", n_("Kimono Jacket"), "UPPER", "SILK_SATIN_88", 2, 36.0,
        True, True, True, 0, 0.44, 0.82,
    ),
    GarmentBlockSpec(
        "PLEATED_SKIRT", n_("Pleated Skirt"), "LOWER", "PLEATED_POLY_TWILL", 2, 14.0,
        False, False, False, 14, 0.36, 0.63,
    ),
    GarmentBlockSpec(
        "ALINE_SKIRT", n_("A-Line Skirt"), "LOWER", "WOOL_GABARDINE", 2, 12.0,
        False, False, False, 0, 0.34, 0.63,
    ),
    GarmentBlockSpec(
        "TAILORED_TROUSERS", n_("Tailored Trousers"), "LOWER", "HEAVY_DENIM", 2, 10.0,
        False, False, False, 0, 0.06, 0.63,
    ),
    GarmentBlockSpec(
        "CARGO_TROUSERS", n_("Cargo Trousers"), "LOWER", "TECHNICAL_NYLON", 2, 16.0,
        False, False, False, 0, 0.06, 0.63,
    ),
    GarmentBlockSpec(
        "SHIFT_DRESS", n_("Tailored Dress"), "FULL", "COTTON_POPLIN", 2, 14.0,
        False, False, False, 0, 0.36, 0.81,
    ),
    GarmentBlockSpec(
        "CAPE", n_("Shoulder Cape"), "UPPER", "WOOL_GABARDINE", 3, 18.0,
        False, True, True, 0, 0.28, 0.83,
    ),
    GarmentBlockSpec(
        "SCARF_RIBBON", n_("Draped Scarf & Ribbon"), "ACCESSORY", "SILK_CHIFFON", 4, 8.0,
        False, True, False, 0, 0.58, 0.83,
    ),
    GarmentBlockSpec(
        "HARNESS_STRAPS", n_("Harness Straps"), "ACCESSORY", "FAUX_LEATHER", 4, 6.0,
        False, True, False, 0, 0.56, 0.82,
    ),
)

GARMENT_BLOCK_LIBRARY = read_only.frozen({b.key: b for b in _RAW_BLOCKS})
GARMENT_BLOCKS = tuple(b.key for b in _RAW_BLOCKS)
GARMENT_BLOCK_CHOICES = tuple((b.key, b.label) for b in _RAW_BLOCKS)


def get_block_spec(block_key):
    key = str(block_key or "").strip().upper()
    spec = GARMENT_BLOCK_LIBRARY.get(key)
    if spec is None:
        raise ValueError("Unknown garment block %r (expected one of %s)" % (block_key, ", ".join(GARMENT_BLOCKS)))
    return spec


GARMENT_PATTERN_CREATE_SCHEMA = obj({
    "alias": ALIAS,
    "name": text(64, default="Tailored Garment"),
    "body_object": POINTER,
    "armature": NULLABLE_POINTER,
    "block": enum(GARMENT_BLOCKS, "FITTED_TEE"),
    "fabric_preset": nullable(enum(FABRIC_PRESETS)),
    "layer_order": nullable(integer(LAYER_ORDER_MIN, LAYER_ORDER_MAX)),
    "ease_mm": nullable(number(0.0, 60.0)),
    "hem_offset_mm": number(-200.0, 200.0, 0.0),
    "pleat_count": nullable(integer(0, 32)),
    "pleat_style": enum(PLEAT_STYLES, "AUTO"),
    "pleat_depth_ratio": number(0.15, 0.95, 0.55),
    "tier_preset": enum(TIER_PRESETS, "NONE"),
    "tier_count": nullable(integer(1, 5)),
    "tier_radial_gap_mm": number(3.0, 25.0, 8.0),
    "tier_colors": array(array(number(0.0, 1.0), 4, 4), 0, 5, []),
    "quad_density_cm": number(0.5, 6.0, 2.8),
    "open_front": nullable({"type": "boolean"}),
    "size_preset": enum(SIZE_GRADING_PRESETS, "AVATAR_FIT"),
}, ["alias", "body_object"])

GARMENT_SEW_DRAPE_SCHEMA = obj({
    "body_object": POINTER,
    "garments": dict(array(POINTER, 0, 6, []), uniqueItems=True),
    "armature": NULLABLE_POINTER,
    "fabric_preset": nullable(enum(FABRIC_PRESETS)),
    "layer_order": nullable(integer(LAYER_ORDER_MIN, LAYER_ORDER_MAX)),
    "layer_gap_mm": number(0.3, 12.0, 2.0),
    "sim_steps": integer(0, MAX_SIM_SUBSTEPS, DEFAULT_STUDIO_SIM_STEPS),
    "seam_stiffness": number(0.5, 1.0, 0.96),
    "variant_seed": integer(0, 999999, 0),
    "self_collision": boolean(True),
    "transfer_weights": boolean(True),
    "weight_smooth_iters": integer(0, 20, 4),
    "tag_spring_chains": boolean(False),
}, ["body_object"])

GARMENT_QUAD_FINALIZE_SCHEMA = obj({
    "body_object": POINTER,
    "clean_fold_strength": number(0.0, 1.0, 0.45),
    "clean_fold_iters": integer(0, 12, 4),
    "weld_seams": boolean(True),
    "metric_uvs": boolean(True),
    "proxy_normal_blend": number(0.0, 0.85, 0.45),
    "recompute_seam_ao": boolean(True),
}, ["body_object"])

GARMENT_TRIM_SHADE_SCHEMA = obj({
    "fabric_preset": nullable(enum(FABRIC_PRESETS)),
    "base_color": RGBA([0.22, 0.28, 0.42, 1.0]),
    "shadow_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "rim_strength": number(0.0, 1.0, 0.18),
    "rolled_hem_mm": number(0.0, 8.0, 2.4),
    "seam_piping_mm": number(0.0, 5.0, 1.4),
    "add_collar": boolean(False),
    "add_hardware": enum(HARDWARE_MODES, "NONE"),
    "costume_trim": enum(("NONE",) + COSTUME_TRIM_KINDS, "NONE"),
    "costume_trim_zone": enum(TRIM_ANCHOR_ZONES, "CHEST_CENTER"),
    "costume_trim_scale": number(0.25, 3.0, 1.0),
    "costume_trim_color": RGBA([0.90, 0.24, 0.52, 1.0]),
    "costume_trim_mirror_x": boolean(True),
    "outline_mm": number(0.0, 5.0, 1.2),
    "bake_seam_ao": boolean(True),
    "material_name": nullable(text(64)),
})

_FOLD_STROKE_SCHEMA = obj({
    "role": enum(FOLD_STROKE_ROLES, "PEAK"),
    "points": array(array(number(-100.0, 100.0), 3, 3), 2, MAX_FOLD_STROKE_POINTS),
}, ["points"])

GARMENT_STYLIZED_FOLDS_SCHEMA = obj({
    "mode": enum(STYLIZED_FOLD_MODES, "PHYSICS_PLANAR_FINISH"),
    "body_object": NULLABLE_POINTER,
    "strokes": array(_FOLD_STROKE_SCHEMA, 0, MAX_FOLD_STROKES, []),
    "mirror_x": boolean(False),
    "peak_offset_mm": number(0.0, 40.0, 10.0),
    "valley_offset_mm": number(0.0, 40.0, 8.0),
    "bevel_width_mm": number(0.0, 25.0, 4.5),
    "bevel_segments": integer(1, 4, 1),
    "crease_angle_deg": number(4.0, 60.0, 14.0),
    "min_clearance_mm": number(0.5, 20.0, 1.8),
    "weighted_normal_weight": integer(1, 100, 50),
    "weighted_normal_thresh": number(0.001, 0.2, 0.01),
    "keep_sharp": boolean(True),
    "viewport_levels": integer(0, 3, 1),
    "render_levels": integer(0, 4, 2),
    "bake_game_normals": boolean(False),
    "apply_subdiv_for_game": boolean(False),
})

GARMENT_STUDIO_SCHEMAS = {
    "garment_pattern_create": GARMENT_PATTERN_CREATE_SCHEMA,
    "garment_sew_drape": GARMENT_SEW_DRAPE_SCHEMA,
    "garment_quad_finalize": GARMENT_QUAD_FINALIZE_SCHEMA,
    "garment_trim_shade": GARMENT_TRIM_SHADE_SCHEMA,
    "garment_stylized_folds": GARMENT_STYLIZED_FOLDS_SCHEMA,
}

GARMENT_STUDIO_KINDS = frozenset(GARMENT_STUDIO_SCHEMAS)
GARMENT_STUDIO_CREATE_KINDS = frozenset({"garment_pattern_create"})
GARMENT_STUDIO_CREATES = {
    "garment_pattern_create": ["object", "mesh", "material"],
    "garment_trim_shade": ["object", "mesh", "material"],
}

GARMENT_STUDIO_MUTATIONS = {
    "garment_pattern_create": ("object", "mesh", "materials", "vertex_groups"),
    "garment_sew_drape": ("object", "mesh", "modifiers", "vertex_groups"),
    "garment_quad_finalize": ("object", "mesh"),
    "garment_trim_shade": ("object", "mesh", "materials", "modifiers", "vertex_groups", "node_groups"),
    "garment_stylized_folds": ("object", "mesh", "modifiers"),
}

GARMENT_STUDIO_NOTES = {
    "garment_pattern_create": (
        "garment_pattern_create: drafts a clean all-quad parametric 2D tailored pattern (14 blocks: tees, shirt, "
        "hoodie with 2-piece hood, tailored open blazer with lapels & collar, kimono jacket with open underarm vent, "
        "pleated/A-line skirts with true overlapping flat-strip pleat_style=KNIFE|BOX|INVERTED_BOX|ACCORDION|WAVE, "
        "pleat_depth_ratio, and coaxial multi-tier tier_preset=NONE|IDOL_4_TIER|PETTICOAT_2_TIER|GOTHIC_3_TIER|ASYMMETRIC_PEPLUM "
        "(tier_count, tier_radial_gap_mm, tier_colors), tailored/cargo trousers, dress, shoulder cape, scarf, harness straps) wrapped around "
        "body_object with 1:1 metric pattern UVs, seam pairs, fold_edge_angles, S/M/L size_preset grading, and boundary groups. "
        "Choose block for cut and fabric_preset for drape. A TAILORED_BLAZER can use JACKET_LEATHER or WOOL_GABARDINE."
    ),
    "garment_sew_drape": (
        "garment_sew_drape: sews pattern seam pairs and drapes target garment (optionally simultaneously with stacked "
        "garments) onto body_object with self-collision and geodesic weights. Omit fabric_preset to reuse each "
        "pattern's fabric. An explicit preset applies to the target garment only."
    ),
    "garment_quad_finalize": (
        "garment_quad_finalize: runs curvature-preserving clean-fold micro-noise filtering, manifold seam welding, "
        "1:1 metric + packed UV generation, proxy-blended smooth garment normals for crisp cel lighting, and Seam AO."
    ),
    "garment_trim_shade": (
        "garment_trim_shade: adds clamped rim-only rolled hems, optional standalone structured collar, curve-swept seam "
        "piping, rigid-frame hardware (BUTTONS/ZIPPER/BUCKLES), stylized fabric shader, and clamped weighted outline."
    ),
    "garment_stylized_folds": (
        "garment_stylized_folds: builds crisp planar stylized cloth folds either via direct polygon fold cutting "
        "(SKETCH_CUT: cut PEAK/VALLEY fold strokes, offset silhouette with optional body clearance clamp, auto-clean "
        "clamped bevel) or via Physics-Drape Planar Fold Finish (PHYSICS_PLANAR_FINISH: detect real draped crest/valley "
        "chains and bevel cleanly), finishing with WeightedNormal (Face Area & Angle) -> Subdivision Surface or "
        "baked game-ready custom split normals."
    ),
}


def canonical_garment_sew_drape(result, _raw=None):
    params, target = result["parameters"], result["target"]
    body = params["body_object"]
    if body == target:
        raise ValueError("garment_sew_drape body_object must differ from target garment")
    if params["armature"] is not None and params["armature"] == target:
        raise ValueError("garment_sew_drape armature must differ from target garment")
    for ref in params["garments"]:
        if ref in (target, body, params["armature"]):
            raise ValueError("garment_sew_drape stacked garments must differ from target, body_object, and armature")


def canonical_garment_quad_finalize(result, _raw=None):
    if result["parameters"]["body_object"] == result["target"]:
        raise ValueError("garment_quad_finalize body_object must differ from target garment")


def canonical_garment_stylized_folds(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if params["body_object"] is not None and params["body_object"] == target:
        raise ValueError("garment_stylized_folds body_object must differ from target garment")
    if params["mode"] == "SKETCH_CUT" and not params["strokes"]:
        raise ValueError("garment_stylized_folds SKETCH_CUT mode requires at least 1 fold stroke")


def canonical_garment_pattern_create(result, _raw=None):
    p = result["parameters"]
    tp = str(p.get("tier_preset") or "NONE").upper()
    tc = p.get("tier_count")
    if (tp != "NONE" or (tc is not None and int(tc) > 1)) and p.get("block") != "PLEATED_SKIRT":
        raise ValueError(
            "garment_pattern_create tier_preset/tier_count > 1 requires block='PLEATED_SKIRT' (got %r)" % p.get("block")
        )


def garment_studio_spec_rules():
    return {
        "garment_pattern_create": canonical_garment_pattern_create,
        "garment_sew_drape": canonical_garment_sew_drape,
        "garment_quad_finalize": canonical_garment_quad_finalize,
        "garment_stylized_folds": canonical_garment_stylized_folds,
    }


def garment_studio_references(operation):
    kind, params = operation["kind"], operation["parameters"]
    if kind not in GARMENT_STUDIO_KINDS:
        return []
    refs = []
    if params.get("body_object") is not None:
        refs.append(params["body_object"])
    if params.get("armature") is not None:
        refs.append(params["armature"])
    if kind == "garment_sew_drape":
        refs.extend(params.get("garments") or ())
    return refs


def garment_studio_written_extra(operation):
    kind, params = operation["kind"], operation["parameters"]
    if kind == "garment_sew_drape":
        return list(params.get("garments") or ())
    return []


def garment_studio_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind not in GARMENT_STUDIO_KINDS:
        return v, e, f
    if kind == "garment_pattern_create":
        dens = max(0.5, float(params.get("quad_density_cm", 2.8)))
        tiers_n = max(1, int(params.get("tier_count") or (4 if str(params.get("tier_preset") or "NONE") != "NONE" else 1)))
        est_f = int(min(MAX_PATTERN_QUADS * tiers_n, max(400, round(2400.0 * (2.8 / dens) ** 2)) * tiers_n))
        return est_f + 200, est_f * 2 + 200, est_f
    if kind == "garment_sew_drape":
        steps = max(1, int(params.get("sim_steps", DEFAULT_STUDIO_SIM_STEPS)))
        layers_n = 1 + len(params.get("garments") or ())
        mult = max(1, (1 + steps // 6) * layers_n)
        return v * mult, e * mult, f * mult
    if kind == "garment_trim_shade":
        mult = 2 if (params.get("rolled_hem_mm", 0.0) > 0 or params.get("seam_piping_mm", 0.0) > 0) else 1
        return v * mult, e * mult, f * mult
    if kind == "garment_stylized_folds":
        sub = int(params.get("viewport_levels", 1)) if params.get("apply_subdiv_for_game") else 0
        mult = 2 * (4 ** min(2, max(0, sub)))
        return v * mult, e * mult, f * mult
    return v, e, f
