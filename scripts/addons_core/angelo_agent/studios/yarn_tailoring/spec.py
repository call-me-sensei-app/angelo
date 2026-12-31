# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts, presets, and limits for Folded Pleats, 3D Yarn Weave & Cloth Sweeps (NO_NUMPY_OK)."""

from ... import read_only
from ...ui_text import n_

# ---------------------------------------------------------------------------
# Track 1 — True Folded Pleats
# ---------------------------------------------------------------------------

PLEAT_STYLES = ("AUTO", "WAVE", "KNIFE", "BOX", "INVERTED_BOX", "ACCORDION")
PLEAT_STYLE_CHOICES = (
    ("AUTO", n_("Auto (Knife)")),
    ("KNIFE", n_("Knife (Folded)")),
    ("BOX", n_("Box Pleats")),
    ("INVERTED_BOX", n_("Inverted Box")),
    ("ACCORDION", n_("Accordion")),
    ("WAVE", n_("Legacy Wave")),
)

FOLD_HOLD_CHOICES = (
    ("0.0", n_("Off (0.0)")),
    ("0.35", n_("Soft (0.35)")),
    ("0.75", n_("Tailored (0.75)")),
    ("0.95", n_("Crisp (0.95)")),
)

# ---------------------------------------------------------------------------
# Track 2 — Render-Time Non-Destructive 3D Yarn-Level Cloth Weave
# ---------------------------------------------------------------------------

YARN_WEAVE_PATTERNS = (
    "PLAIN",
    "TWILL_2_2",
    "TWILL_3_1",
    "SATIN_4",
    "BASKET_2_2",
    "JERSEY_KNIT",
    "RIB_KNIT",
)
YARN_WEAVE_PATTERN_CHOICES = (
    ("TWILL_2_2", n_("2/2 Twill (Uniform / Gabardine)")),
    ("PLAIN", n_("Plain Weave (Tabby / Cotton)")),
    ("TWILL_3_1", n_("3/1 Twill (Denim)")),
    ("SATIN_4", n_("4-Harness Satin (Crowfoot)")),
    ("BASKET_2_2", n_("2×2 Basketweave")),
    ("JERSEY_KNIT", n_("Jersey Knit Loops")),
    ("RIB_KNIT", n_("Rib Knit Columns")),
)

YARN_COVERAGE_MODES = ("FULL", "ROI_PATCH")
YARN_COVERAGE_CHOICES = (
    ("FULL", n_("Full Garment")),
    ("ROI_PATCH", n_("Macro ROI Patch")),
)

YARN_RENDER_MODES = ("CURVES", "TUBE_MESH")
YARN_RENDER_MODE_CHOICES = (
    ("CURVES", n_("Curves (Hair)")),
    ("TUBE_MESH", n_("3D Tubes")),
)

YARN_HEM_STRIPE_CHOICES = (
    ("0", n_("No Stripes")),
    ("2", n_("2 Hem Stripes")),
    ("3", n_("3 Hem Stripes")),
)

YARN_FUZZ_CHOICES = (
    ("0.0", n_("Fuzz Off")),
    ("0.35", n_("Soft Fuzz")),
    ("0.70", n_("Wool Halo")),
)

YARN_WEAVE_META_PROP = "angelo_yarn_weave_meta"
YARN_WEAVE_PENDING_PROP = "_angelo_pending_yarn_weave"
YARN_OWNER_ID_PROP = "angelo_yarn_owner_id"
YARN_WEAVE_MOD_NAME = "Angelo_YarnWeave_Bind"
YARN_WEAVE_NG_PREFIX = "Angelo_YarnWeave_Bind_GN"
YARN_WEAVE_MAT_PREFIX = "Angelo_YarnWeave_Mat"
YARN_WEAVE_OBJ_SUFFIX = "_AngeloYarnWeave"

YARN_ATTR_UV = "angelo_yarn_uv"
YARN_ATTR_CRIMP = "angelo_yarn_crimp"
YARN_ATTR_RADIUS = "angelo_yarn_radius"
YARN_ATTR_COLOR = "angelo_yarn_color"
YARN_ATTR_LOD_KEEP = "angelo_yarn_lod_keep"
YARN_ATTR_KIND = "angelo_yarn_kind"
YARN_ATTR_FUZZ_OFF = "angelo_yarn_fuzz_off"

DEFAULT_YARN_MAX_POINTS = 250000
HARD_YARN_MAX_POINTS = 600000
MIN_YARN_SPACING_MM = 0.25
MAX_YARN_SPACING_MM = 25.0
DEFAULT_YARN_SEED = 17

# Calibrated crossing separation (2 * crimp_mm >= 2 * yarn_radius_mm on woven crossings)
# so warp & weft centerlines stay physically distinct before slub variation.
YARN_WEAVE_PRESETS = read_only.frozen({
    "PLAIN": {
        "warp_spacing_mm": 1.2, "weft_spacing_mm": 1.2, "yarn_radius_mm": 0.34,
        "crimp_mm": 0.36, "roughness": 0.72, "sheen": 0.55,
    },
    "TWILL_2_2": {
        "warp_spacing_mm": 1.0, "weft_spacing_mm": 0.9, "yarn_radius_mm": 0.30,
        "crimp_mm": 0.32, "roughness": 0.64, "sheen": 0.60,
    },
    "TWILL_3_1": {
        "warp_spacing_mm": 1.1, "weft_spacing_mm": 1.0, "yarn_radius_mm": 0.34,
        "crimp_mm": 0.36, "roughness": 0.78, "sheen": 0.40,
    },
    "SATIN_4": {
        "warp_spacing_mm": 0.85, "weft_spacing_mm": 0.85, "yarn_radius_mm": 0.26,
        "crimp_mm": 0.28, "roughness": 0.26, "sheen": 0.85,
    },
    "BASKET_2_2": {
        "warp_spacing_mm": 1.4, "weft_spacing_mm": 1.4, "yarn_radius_mm": 0.42,
        "crimp_mm": 0.44, "roughness": 0.76, "sheen": 0.45,
    },
    "JERSEY_KNIT": {
        "warp_spacing_mm": 1.6, "weft_spacing_mm": 1.3, "yarn_radius_mm": 0.42,
        "crimp_mm": 0.44, "roughness": 0.80, "sheen": 0.65,
    },
    "RIB_KNIT": {
        "warp_spacing_mm": 1.8, "weft_spacing_mm": 1.4, "yarn_radius_mm": 0.46,
        "crimp_mm": 0.48, "roughness": 0.82, "sheen": 0.68,
    },
})

# ---------------------------------------------------------------------------
# Track 3 — Cloth Physics Parameter Sweep & Side-by-Side Comparison Grid
# ---------------------------------------------------------------------------

SWEEP_COLLECTION_PREFIX = "Angelo_ClothSweep_"
SWEEP_META_PROP = "angelo_cloth_sweep_meta"
SWEEP_VARIANT_PROP = "angelo_cloth_sweep_variant"
SWEEP_OWNER_ID_PROP = "angelo_cloth_sweep_owner_id"
SWEEP_PENDING_PROP = "_angelo_pending_cloth_sweep"
MAX_SWEEP_VARIANTS = 9
DEFAULT_SWEEP_STIFFNESS = (0.4, 1.0, 2.5)
DEFAULT_SWEEP_FOLD_MEMORY = (0.15, 0.80)

SWEEP_PRESET_MATRICES = read_only.frozen({
    "STIFFNESS_X_FOLD": {
        "label": n_("Stiffness × Fold (6 Variants)"),
        "stiffness_values": (0.4, 1.0, 2.5),
        "fold_memory_values": (0.15, 0.80),
    },
    "PLEAT_CRISP_SCALE": {
        "label": n_("Pleat Hold Scale (6 Variants)"),
        "stiffness_values": (0.8, 1.4),
        "fold_memory_values": (0.0, 0.45, 0.90),
    },
    "DRAPE_SOFT_TO_RIGID": {
        "label": n_("Soft to Rigid (4 Variants)"),
        "stiffness_values": (0.25, 0.75, 1.5, 3.5),
        "fold_memory_values": (0.35,),
    },
})
SWEEP_PRESET_CHOICES = tuple((k, v["label"]) for k, v in SWEEP_PRESET_MATRICES.items())


def resolve_pleat_style(block_key, pleat_style="AUTO", pleat_count=0):
    """Resolve effective pleat style keeping non-pleated blocks and explicit WAVE untouched."""
    style = str(pleat_style or "AUTO").strip().upper()
    if style not in PLEAT_STYLES:
        raise ValueError(f"Unknown pleat_style {pleat_style!r}; expected one of {', '.join(PLEAT_STYLES)}")
    if style == "AUTO":
        if str(block_key or "").strip().upper() == "PLEATED_SKIRT" and int(pleat_count or 0) > 0:
            return "KNIFE"
        return "WAVE"
    return style


def build_sweep_matrix_detailed(
    *,
    stiffness_values=None,
    fold_memory_values=None,
    fabric_presets=None,
    max_variants=MAX_SWEEP_VARIANTS,
):
    """Build deterministic variant list + warnings for ``deformable_physics_sim(PARAM_SWEEP)``."""
    cap = max(2, min(MAX_SWEEP_VARIANTS, int(max_variants or MAX_SWEEP_VARIANTS)))
    stiffs = [max(0.05, min(20.0, float(v))) for v in (stiffness_values or ())]
    folds = [max(0.0, min(1.0, float(v))) for v in (fold_memory_values or ())]
    fabs = [str(f).strip().upper() for f in (fabric_presets or ()) if str(f).strip()]
    warnings = []

    variants = []
    if fabs and not stiffs and not folds:
        if len(fabs) < 2:
            raise ValueError("Cloth parameter sweep requires at least 2 variants (supply >= 2 sweep_fabrics or stiffness/fold values)")
        if len(fabs) > cap:
            warnings.append(f"Requested {len(fabs)} fabric variants; capped to {cap} (MAX_SWEEP_VARIANTS={MAX_SWEEP_VARIANTS}).")
        for idx, fab in enumerate(fabs[:cap]):
            variants.append({
                "index": idx,
                "label": fab.replace("_", " ").title(),
                "fabric_preset": fab,
                "stiffness_scale": 1.0,
                "fold_memory": 0.0,
            })
        return variants, warnings

    if not stiffs:
        stiffs = list(DEFAULT_SWEEP_STIFFNESS)
    if not folds:
        folds = list(DEFAULT_SWEEP_FOLD_MEMORY)

    total_requested = len(stiffs) * len(folds)
    if total_requested < 2:
        raise ValueError(
            "Cloth parameter sweep requires at least 2 variants "
            "(provide >= 2 sweep_stiffness values, >= 2 sweep_fold_memory values, or >= 2 sweep_fabrics)"
        )
    if total_requested > cap:
        warnings.append(
            f"Requested {len(stiffs)}×{len(folds)}={total_requested} sweep variants; "
            f"capped to first {cap} (MAX_SWEEP_VARIANTS={MAX_SWEEP_VARIANTS})."
        )

    base_fab = fabs[0] if fabs else None
    idx = 0
    for fm in folds:
        for st in stiffs:
            if idx >= cap:
                break
            fab = fabs[idx] if idx < len(fabs) else base_fab
            lbl = f"S{st:g} · FM{fm:g}"
            if fab and len(fabs) > 1:
                lbl = f"{fab[:10]} · {lbl}"
            variants.append({
                "index": idx,
                "label": lbl,
                "fabric_preset": fab,
                "stiffness_scale": round(st, 4),
                "fold_memory": round(fm, 4),
            })
            idx += 1
        if idx >= cap:
            break
    return variants, warnings


def build_sweep_matrix(
    *,
    stiffness_values=None,
    fold_memory_values=None,
    fabric_presets=None,
    max_variants=MAX_SWEEP_VARIANTS,
):
    """Build deterministic list of variant dicts for ``deformable_physics_sim(PARAM_SWEEP)``."""
    variants, _warnings = build_sweep_matrix_detailed(
        stiffness_values=stiffness_values,
        fold_memory_values=fold_memory_values,
        fabric_presets=fabric_presets,
        max_variants=max_variants,
    )
    return variants
