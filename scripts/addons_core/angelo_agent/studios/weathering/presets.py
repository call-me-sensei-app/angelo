# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Curated procedural weathering presets referencing ``pbr_paint_v2`` palettes (NO_NUMPY_OK)."""

from __future__ import annotations

from ...ui_text import n_
from ..pbr_paint_v2.presets import SMART_MATERIAL_PRESETS_V2


def _palette_rgb(
    preset_id: str,
    key: str,
    fallback: tuple[float, float, float],
    *,
    max_luma: float | None = None,
) -> tuple[float, float, float]:
    src = SMART_MATERIAL_PRESETS_V2.get(preset_id) or {}
    val = src.get(key)
    rgb = (float(val[0]), float(val[1]), float(val[2])) if (val and len(val) >= 3) else fallback
    if max_luma is not None:
        luma = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
        if luma > max_luma and luma > 1e-6:
            scale = max_luma / luma
            rgb = (round(rgb[0] * scale, 4), round(rgb[1] * scale, 4), round(rgb[2] * scale, 4))
    return rgb


# Single-source linear-RGB PBR weathering layer colors derived from pbr_paint_v2 palettes
# and clamped into physically grounded linear albedos so rust/moss/grime read crisply under AgX.
LAYER_PALETTES = {
    "rust": _palette_rgb("CAST_IRON_RUST", "cavity_color", (0.20, 0.055, 0.018), max_luma=0.11),
    "moss": _palette_rgb("MOSSY_COBBLESTONE", "cavity_color", (0.045, 0.105, 0.022), max_luma=0.075),
    "grime": _palette_rgb("ARCHITECTURAL_CONCRETE", "cavity_color", (0.032, 0.029, 0.026), max_luma=0.035),
    "damp": (0.03, 0.03, 0.028),
    "peel": _palette_rgb("WORN_STEEL", "edge_color", (0.62, 0.63, 0.65)),
    "dust": (0.36, 0.33, 0.27),
    "snow": (0.91, 0.95, 0.98),
    "frost": (0.78, 0.88, 0.96),
}

PRESET_SPECS = {
    "RUSTED_CORRUGATED": {
        "label": n_("Rusted Corrugated"),
        "palette_ref": "CAST_IRON_RUST",
        "swatch": (0.48, 0.22, 0.11),
        "knobs": {"strength": 1.0, "rust": 0.85, "moss": 0.15, "grime": 0.45, "damp": 0.40, "peel": 0.35, "dust": 0.10},
        "masks": {"ground_height_m": 0.55, "contact_radius_m": 0.45, "drip_length_m": 1.4, "slope_up_deg": 35.0},
        "shell": {"dent_depth_m": 0.008, "erosion": 0.20},
        "growth_mode": "NONE",
        "scatter_density": 0.0,
    },
    "MOSSY_RUIN": {
        "label": n_("Mossy Ruin"),
        "palette_ref": "MOSSY_COBBLESTONE",
        "swatch": (0.20, 0.36, 0.14),
        "knobs": {"strength": 1.0, "rust": 0.10, "moss": 0.90, "grime": 0.55, "damp": 0.65, "peel": 0.15, "dust": 0.05},
        "masks": {"ground_height_m": 0.85, "contact_radius_m": 0.60, "drip_length_m": 1.0, "slope_up_deg": 45.0},
        "shell": {"dent_depth_m": 0.0, "erosion": 0.0},
        "growth_mode": "IVY",
        "scatter_density": 4.0,
    },
    "URBAN_GRIME": {
        "label": n_("Urban Grime"),
        "palette_ref": "ARCHITECTURAL_CONCRETE",
        "swatch": (0.28, 0.27, 0.25),
        "knobs": {"strength": 0.95, "rust": 0.25, "moss": 0.10, "grime": 0.85, "damp": 0.55, "peel": 0.20, "dust": 0.25},
        "masks": {"ground_height_m": 0.70, "contact_radius_m": 0.50, "drip_length_m": 1.6, "slope_up_deg": 30.0},
        "shell": {"dent_depth_m": 0.0, "erosion": 0.0},
        "growth_mode": "NONE",
        "scatter_density": 2.0,
    },
    "DAMP_FLOODLINE": {
        "label": n_("Damp Floodline"),
        "palette_ref": "ARCHITECTURAL_CONCRETE",
        "swatch": (0.16, 0.20, 0.18),
        "knobs": {"strength": 1.0, "rust": 0.15, "moss": 0.35, "grime": 0.45, "damp": 0.95, "peel": 0.10, "dust": 0.0},
        "masks": {"ground_height_m": 0.95, "contact_radius_m": 0.40, "drip_length_m": 0.5, "slope_up_deg": 30.0},
        "shell": {"dent_depth_m": 0.0, "erosion": 0.0},
        "growth_mode": "NONE",
        "scatter_density": 0.0,
    },
    "DUSTY_INTERIOR": {
        "label": n_("Dusty Interior"),
        "palette_ref": "WORN_STEEL",
        "swatch": (0.56, 0.52, 0.45),
        "knobs": {"strength": 0.85, "rust": 0.05, "moss": 0.0, "grime": 0.30, "damp": 0.0, "peel": 0.15, "dust": 0.90},
        "masks": {"ground_height_m": 0.30, "contact_radius_m": 0.35, "drip_length_m": 0.2, "slope_up_deg": 40.0},
        "shell": {"dent_depth_m": 0.0, "erosion": 0.0},
        "growth_mode": "NONE",
        "scatter_density": 0.0,
    },
    "PEELING_PAINT": {
        "label": n_("Peeling Paint"),
        "palette_ref": "WORN_STEEL",
        "swatch": (0.58, 0.56, 0.52),
        "knobs": {"strength": 1.0, "rust": 0.40, "moss": 0.05, "grime": 0.40, "damp": 0.25, "peel": 0.90, "dust": 0.15},
        "masks": {"ground_height_m": 0.50, "contact_radius_m": 0.40, "drip_length_m": 1.1, "slope_up_deg": 35.0},
        "shell": {"dent_depth_m": 0.004, "erosion": 0.0},
        "growth_mode": "NONE",
        "scatter_density": 0.0,
    },
    "SOOT_SCORCH": {
        "label": n_("Soot & Scorch"),
        "palette_ref": "ARCHITECTURAL_CONCRETE",
        "swatch": (0.14, 0.12, 0.11),
        "knobs": {"strength": 1.0, "rust": 0.20, "moss": 0.0, "grime": 0.95, "damp": 0.10, "peel": 0.45, "dust": 0.30},
        "masks": {"ground_height_m": 0.60, "contact_radius_m": 0.65, "drip_length_m": 1.8, "slope_up_deg": 25.0},
        "shell": {"dent_depth_m": 0.006, "erosion": 0.15},
        "growth_mode": "NONE",
        "scatter_density": 0.0,
    },
    "POST_APOC_SHACK": {
        "label": n_("Post-Apoc Overgrown"),
        "palette_ref": "CAST_IRON_RUST",
        "swatch": (0.34, 0.32, 0.16),
        "knobs": {"strength": 1.0, "rust": 0.80, "moss": 0.75, "grime": 0.65, "damp": 0.60, "peel": 0.40, "dust": 0.15},
        "masks": {"ground_height_m": 0.75, "contact_radius_m": 0.55, "drip_length_m": 1.5, "slope_up_deg": 42.0},
        "shell": {"dent_depth_m": 0.010, "erosion": 0.25},
        "growth_mode": "IVY",
        "scatter_density": 5.0,
    },
    "WINTER_SNOWFALL": {
        "label": n_("Winter Snowfall & Frost"),
        "palette_ref": "ARCHITECTURAL_CONCRETE",
        "swatch": (0.86, 0.92, 0.97),
        "knobs": {"strength": 1.0, "rust": 0.0, "moss": 0.0, "grime": 0.05, "damp": 0.25, "peel": 0.0, "dust": 0.85,
                  "snow": 0.95, "frost": 0.55},
        "masks": {"ground_height_m": 0.60, "contact_radius_m": 0.45, "drip_length_m": 0.4, "slope_up_deg": 52.0},
        "shell": {"dent_depth_m": 0.0, "erosion": 0.0},
        "growth_mode": "NONE",
        "scatter_density": 0.0,
    },
}


def resolve_preset_knobs(preset_name: str, overrides: dict | None = None) -> dict[str, float]:
    """Return merged per-object weathering knob floats for ``preset_name`` + explicit overrides."""
    spec = PRESET_SPECS.get(str(preset_name or "RUSTED_CORRUGATED").upper(), PRESET_SPECS["RUSTED_CORRUGATED"])
    knobs = dict(spec["knobs"])
    knobs.setdefault("snow", 0.0)
    knobs.setdefault("frost", 0.0)
    knobs["erosion"] = float(spec["shell"].get("erosion", 0.0))
    if overrides:
        for key in ("strength", "rust", "moss", "grime", "damp", "peel", "dust", "snow", "frost", "erosion"):
            val = overrides.get(key)
            if val is not None:
                knobs[key] = max(0.0, min(1.0, float(val)))
    return knobs
