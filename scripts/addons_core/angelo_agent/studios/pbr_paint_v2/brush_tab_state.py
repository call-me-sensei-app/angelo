# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Painterly Brush & Dynamics tab constants, state init, and lossless config round-trip (NO_NUMPY_OK)."""

import copy

from ...ui_text import n_
from .brush_spec import PAINTERLY_BRUSH_PRESETS, deep_merge, default_brush_config

BRUSH_PRESET_LABEL = n_("Brush Preset")
TIP_LABEL = n_("Brush Tip (Procedural / .abr)")
HARDNESS_LABEL = n_("Tip Hardness")
SPACING_LABEL = n_("Spacing")
ROUNDNESS_LABEL = n_("Tip Roundness")
ANGLE_LABEL = n_("Tip Angle")
FLOW_LABEL = n_("Brush Flow")
STROKE_OPACITY_LABEL = n_("Stroke Opacity")
NOISE_LABEL = n_("Edge Noise")
BUILDUP_LABEL = n_("Build-up (Airbrush)")
SMOOTHING_LABEL = n_("Stroke Smoothing")
LOCK_LABEL = n_("Keep when changing brush")
IMPORT_BTN = n_("Import .abr...")
SAVE_PRESET_BTN = n_("Save")
DEL_PRESET_BTN = n_("Delete")
RESET_PRESET_BTN = n_("Reset")
SWAP_FGBG_BTN = n_("Swap FG / BG")

PAINT_MODE_CHOICES = (("CHANNELS", n_("Paint")), ("ERASE", n_("Erase")), ("MASK", n_("Mask")))
CHANNEL_CHOICES = (("ALL", n_("All PBR")), ("COLOR", n_("Color")), ("RMH", n_("RMH")))
SPACE_CHOICES = (("UV", n_("UV Space")), ("SCENE", n_("Scene 3D")))

FG_SWATCHES = (
    ("FG_TERRACOTTA", n_("Clay"), (0.85, 0.35, 0.25, 1.0)),
    ("FG_TEAL", n_("Teal"), (0.14, 0.56, 0.62, 1.0)),
    ("FG_OCHRE", n_("Ochre"), (0.88, 0.66, 0.22, 1.0)),
    ("FG_FOREST", n_("Moss"), (0.24, 0.48, 0.28, 1.0)),
    ("FG_CREAM", n_("Bone"), (0.94, 0.91, 0.84, 1.0)),
    ("FG_INK", n_("Ink"), (0.12, 0.12, 0.14, 1.0)),
)
BG_SWATCHES = (
    ("BG_WHITE", n_("White"), (1.0, 1.0, 1.0, 1.0)),
    ("BG_TEAL", n_("Teal"), (0.12, 0.35, 0.42, 1.0)),
    ("BG_AMBER", n_("Amber"), (0.90, 0.52, 0.18, 1.0)),
    ("BG_CREAM", n_("Cream"), (0.92, 0.89, 0.82, 1.0)),
    ("BG_PLUM", n_("Plum"), (0.36, 0.18, 0.32, 1.0)),
    ("BG_SLATE", n_("Slate"), (0.20, 0.23, 0.29, 1.0)),
)

BUILTIN_PRESET_CHOICES = tuple((k, v["label"]) for k, v in PAINTERLY_BRUSH_PRESETS.items())
BUILTIN_TIP_CHOICES = (
    ("ROUND_SOFT", n_("Round Soft")),
    ("SQUARE_CHISEL", n_("Square Chisel")),
    ("GRUNGE_SPATTER", n_("Grunge Spatter")),
    ("CRACK_STAMP", n_("Crack Stamp")),
    ("RIVET_BOLT", n_("Rivet Bolt")),
    ("STITCH_SEAM", n_("Stitch Seam")),
    ("BARK_GRAIN", n_("Bark Grain")),
    ("FABRIC_WEAVE", n_("Fabric Weave")),
    ("CHALK_BLOCK", n_("Chalk Block")),
    ("ROUGH_BRISTLE", n_("Rough Bristle")),
    ("CROSSHATCH", n_("Crosshatch")),
    ("SOFT_CHARCOAL", n_("Soft Charcoal")),
    ("WATERCOLOR_BLOB", n_("Watercolor Blob")),
    ("SKIN_PORE", n_("Skin Pore")),
)
CTRL_CHOICES = (
    ("OFF", n_("Off")),
    ("PEN_PRESSURE", n_("Pen Pressure")),
    ("PEN_TILT", n_("Pen Tilt")),
    ("FADE", n_("Fade")),
)
ANG_CTRL_CHOICES = (
    ("OFF", n_("Off")),
    ("DIRECTION", n_("Direction")),
    ("INITIAL_DIRECTION", n_("Initial Direction")),
    ("PEN_TILT", n_("Pen Tilt")),
    ("PEN_PRESSURE", n_("Pen Pressure")),
)
DUAL_MODE_CHOICES = (
    ("MULTIPLY", n_("Multiply")),
    ("DARKEN", n_("Darken")),
    ("OVERLAY", n_("Overlay")),
    ("COLOR_BURN", n_("Color Burn")),
    ("LINEAR_BURN", n_("Linear Burn")),
    ("HARD_MIX", n_("Hard Mix")),
)
CTRL_LABEL_MAP = dict(CTRL_CHOICES)
ANG_LABEL_MAP = dict(ANG_CTRL_CHOICES)
DUAL_LABEL_MAP = dict(DUAL_MODE_CHOICES)

BRUSH_SLIDER_SPECS = {
    "brush_hardness": ("brush_hardness", 0.0, 0.99, 0.05),
    "brush_spacing": ("brush_spacing", 0.01, 2.0, 0.02),
    "brush_roundness": ("brush_roundness", 0.05, 1.0, 0.05),
    "brush_angle": ("brush_angle", -180.0, 180.0, 10.0),
    "brush_flow": ("brush_flow", 0.01, 1.0, 0.05),
    "stroke_opacity": ("stroke_opacity", 0.05, 1.0, 0.05),
    "size_jitter": ("size_jitter", 0.0, 1.0, 0.05),
    "min_diameter": ("min_diameter", 0.0, 1.0, 0.05),
    "angle_jitter": ("angle_jitter", 0.0, 1.0, 0.05),
    "roundness_jitter": ("roundness_jitter", 0.0, 1.0, 0.05),
    "scatter_amount": ("scatter_amount", 0.0, 5.0, 0.1),
    "scatter_count": ("scatter_count", 1, 16, 1),
    "scatter_count_jitter": ("scatter_count_jitter", 0.0, 1.0, 0.05),
    "dual_scale": ("dual_scale", 0.1, 3.0, 0.05),
    "dual_spacing": ("dual_spacing", 0.02, 2.0, 0.05),
    "dual_scatter": ("dual_scatter", 0.0, 4.0, 0.1),
    "dual_count": ("dual_count", 1, 16, 1),
    "flow_jitter": ("flow_jitter", 0.0, 1.0, 0.05),
    "opacity_jitter": ("opacity_jitter", 0.0, 1.0, 0.05),
    "fg_bg_jitter": ("fg_bg_jitter", 0.0, 1.0, 0.05),
    "hue_jitter": ("hue_jitter", 0.0, 1.0, 0.05),
    "sat_jitter": ("sat_jitter", 0.0, 1.0, 0.05),
    "bri_jitter": ("bri_jitter", 0.0, 1.0, 0.05),
    "rough_jitter": ("rough_jitter", 0.0, 1.0, 0.05),
    "height_jitter": ("height_jitter", 0.0, 1.0, 0.05),
    "wet_width": ("wet_width", 0.02, 0.5, 0.02),
    "wet_strength": ("wet_strength", 0.0, 1.0, 0.05),
    "wet_darken": ("wet_darken", 0.0, 1.0, 0.05),
    "wet_ridge": ("wet_ridge", 0.0, 1.0, 0.05),
    "brush_noise": ("brush_noise", 0.0, 1.0, 0.05),
    "brush_buildup": ("brush_buildup", 0.0, 1.0, 0.05),
    "smoothing_px": ("smoothing_px", 0.0, 48.0, 2.0),
    "pbr_roughness": ("pbr_roughness", 0.0, 1.0, 0.05),
    "pbr_metallic": ("pbr_metallic", 0.0, 1.0, 0.05),
    "pbr_height": ("pbr_height", -1.0, 1.0, 0.05),
    "fg_r": ("fg_r", 0.0, 1.0, 0.05),
    "fg_g": ("fg_g", 0.0, 1.0, 0.05),
    "fg_b": ("fg_b", 0.0, 1.0, 0.05),
}


def init_brush_state(card):
    card.brush_preset = "ROUND_SOFT"
    card.paint_target, card.paint_channels, card.radius_space = "CHANNELS", "ALL", "UV"
    card.preset_page = 0
    card.brush_hardness, card.brush_spacing, card.brush_flow, card.stroke_opacity = 0.55, 0.25, 0.85, 1.0
    card.brush_roundness, card.brush_angle = 1.0, 0.0
    card.pbr_roughness, card.pbr_metallic, card.pbr_height = 0.35, 0.0, 0.15
    card.size_jitter, card.min_diameter, card.size_control = 0.0, 0.0, "OFF"
    card.angle_jitter, card.angle_control, card.roundness_jitter = 0.0, "OFF", 0.0
    card.flip_x_jitter, card.flip_y_jitter = False, False
    card.scatter_amount, card.scatter_both, card.scatter_count, card.scatter_count_jitter = 0.0, False, 1, 0.0
    card.dual_enabled, card.dual_tip, card.dual_mode = False, "GRUNGE_SPATTER", "MULTIPLY"
    card.dual_scale, card.dual_spacing, card.dual_scatter, card.dual_count, card.dual_flip = 0.6, 0.25, 0.0, 1, False
    card.flow_jitter, card.flow_control, card.opacity_jitter, card.opacity_control = 0.0, "OFF", 0.0, "OFF"
    card.fg_swatch, card.bg_swatch = "FG_TERRACOTTA", "BG_WHITE"
    card.fg_color, card.bg_color = [0.85, 0.35, 0.25, 1.0], [1.0, 1.0, 1.0, 1.0]
    card.fg_r, card.fg_g, card.fg_b = 0.85, 0.35, 0.25
    card.fg_bg_jitter, card.color_per_tip = 0.0, True
    card.hue_jitter = card.sat_jitter = card.bri_jitter = card.rough_jitter = card.height_jitter = 0.0
    card.wet_enabled, card.wet_width, card.wet_strength, card.wet_darken, card.wet_ridge = False, 0.14, 0.55, 0.25, 0.04
    card.brush_noise, card.brush_buildup, card.smoothing_px = 0.0, 0.0, 0.0
    card.open_dyn_section, card.dyn_locks = None, set()
    card._brush_extra = default_brush_config()


def brush_version_tuple(card):
    return (
        card.brush_preset, card.paint_target, card.paint_channels, card.radius_space, card.preset_page,
        card.brush_hardness, card.brush_spacing, card.brush_roundness, card.brush_angle,
        card.brush_flow, card.stroke_opacity, card.pbr_roughness, card.pbr_metallic, card.pbr_height,
        card.size_jitter, card.min_diameter, card.size_control, card.angle_jitter, card.angle_control,
        card.roundness_jitter, card.flip_x_jitter, card.flip_y_jitter,
        card.scatter_amount, card.scatter_both, card.scatter_count, card.scatter_count_jitter,
        card.dual_enabled, card.dual_tip, card.dual_mode, card.dual_scale, card.dual_spacing,
        card.dual_scatter, card.dual_count, card.dual_flip,
        card.flow_jitter, card.flow_control, card.opacity_jitter, card.opacity_control,
        card.fg_swatch, card.bg_swatch, tuple(card.fg_color), tuple(card.bg_color),
        card.fg_bg_jitter, card.color_per_tip, card.hue_jitter, card.sat_jitter, card.bri_jitter,
        card.rough_jitter, card.height_jitter, card.wet_enabled, card.wet_width, card.wet_strength,
        card.wet_darken, card.wet_ridge, card.brush_noise, card.brush_buildup, card.smoothing_px,
        card.open_dyn_section, tuple(sorted(card.dyn_locks)),
    )


def serialize_brush_config(card):
    """Build lossless canonical ``BRUSH`` dict preserving all non-UI preset fields."""
    base = default_brush_config()
    deep_merge(base, copy.deepcopy(getattr(card, "_brush_extra", None) or {}))
    cfg = base
    cfg["tip"].update({
        "id": str(card.stencil or "ROUND_SOFT"), "spacing": float(card.brush_spacing),
        "roundness": float(card.brush_roundness), "angle": float(card.brush_angle),
    })
    cfg["shape"]["size"].update({"jitter": float(card.size_jitter), "min": float(card.min_diameter), "control": card.size_control})
    cfg["shape"]["angle"].update({"jitter": float(card.angle_jitter), "control": card.angle_control})
    cfg["shape"]["roundness"].update({"jitter": float(card.roundness_jitter)})
    cfg["shape"]["flip_x_jitter"] = bool(card.flip_x_jitter)
    cfg["shape"]["flip_y_jitter"] = bool(card.flip_y_jitter)
    cfg["scatter"].update({
        "amount": float(card.scatter_amount), "both_axes": bool(card.scatter_both),
        "count": int(card.scatter_count), "count_jitter": float(card.scatter_count_jitter),
    })
    if card.dual_enabled:
        prev_dual = (getattr(card, "_brush_extra", None) or {}).get("dual") or {}
        cfg["dual"] = {
            "tip": str(card.dual_tip), "mode": str(card.dual_mode), "scale": float(card.dual_scale),
            "spacing": float(card.dual_spacing), "scatter": float(card.dual_scatter),
            "both_axes": bool(prev_dual.get("both_axes", False)),
            "count": int(card.dual_count), "flip": bool(card.dual_flip),
        }
    else:
        cfg["dual"] = None
    cfg["transfer"]["flow"].update({"jitter": float(card.flow_jitter), "control": card.flow_control})
    cfg["transfer"]["opacity"].update({"jitter": float(card.opacity_jitter), "control": card.opacity_control})
    cfg["color"]["fg_bg"].update({"jitter": float(card.fg_bg_jitter)})
    cfg["color"].update({
        "per_tip": bool(card.color_per_tip), "background": list(card.bg_color),
        "hue": float(card.hue_jitter), "saturation": float(card.sat_jitter),
        "brightness": float(card.bri_jitter), "roughness": float(card.rough_jitter),
        "height": float(card.height_jitter),
    })
    cfg["wet_edges"] = ({
        "width": float(card.wet_width), "strength": float(card.wet_strength),
        "darken": float(card.wet_darken), "ridge": float(card.wet_ridge),
    } if card.wet_enabled else None)
    cfg["noise"] = float(card.brush_noise)
    cfg["buildup"] = float(card.brush_buildup)
    return cfg


def load_brush_config_into_card(card, cfg, *, hardness=None, flow=None, opacity=None):
    full = default_brush_config()
    deep_merge(full, cfg or {})
    card._brush_extra = copy.deepcopy(full)
    tip = full["tip"]
    if tip.get("id"):
        card.stencil = str(tip["id"])
    card.brush_spacing, card.brush_roundness, card.brush_angle = float(tip["spacing"]), float(tip["roundness"]), float(tip["angle"])
    if hardness is not None:
        card.brush_hardness = float(hardness)
    if flow is not None:
        card.brush_flow = float(flow)
    if opacity is not None:
        card.stroke_opacity = float(opacity)
    shp = full["shape"]
    card.size_jitter, card.min_diameter, card.size_control = float(shp["size"]["jitter"]), float(shp["size"]["min"]), str(shp["size"]["control"])
    card.angle_jitter, card.angle_control, card.roundness_jitter = float(shp["angle"]["jitter"]), str(shp["angle"]["control"]), float(shp["roundness"]["jitter"])
    card.flip_x_jitter, card.flip_y_jitter = bool(shp["flip_x_jitter"]), bool(shp["flip_y_jitter"])
    sct = full["scatter"]
    card.scatter_amount, card.scatter_both = float(sct["amount"]), bool(sct["both_axes"])
    card.scatter_count, card.scatter_count_jitter = int(sct["count"]), float(sct["count_jitter"])
    dual = full["dual"]
    card.dual_enabled = isinstance(dual, dict)
    if card.dual_enabled:
        card.dual_tip, card.dual_mode = str(dual["tip"]), str(dual["mode"])
        card.dual_scale, card.dual_spacing, card.dual_scatter = float(dual["scale"]), float(dual["spacing"]), float(dual["scatter"])
        card.dual_count, card.dual_flip = int(dual["count"]), bool(dual["flip"])
    trn = full["transfer"]
    card.flow_jitter, card.flow_control = float(trn["flow"]["jitter"]), str(trn["flow"]["control"])
    card.opacity_jitter, card.opacity_control = float(trn["opacity"]["jitter"]), str(trn["opacity"]["control"])
    col = full["color"]
    card.fg_bg_jitter, card.color_per_tip = float(col["fg_bg"]["jitter"]), bool(col["per_tip"])
    if isinstance(col.get("background"), list) and len(col["background"]) == 4:
        card.bg_color = [float(v) for v in col["background"]]
    card.hue_jitter, card.sat_jitter, card.bri_jitter = float(col["hue"]), float(col["saturation"]), float(col["brightness"])
    card.rough_jitter, card.height_jitter = float(col["roughness"]), float(col["height"])
    wet = full["wet_edges"]
    card.wet_enabled = isinstance(wet, dict)
    if card.wet_enabled:
        card.wet_width, card.wet_strength = float(wet["width"]), float(wet["strength"])
        card.wet_darken, card.wet_ridge = float(wet["darken"]), float(wet["ridge"])
    card.brush_noise, card.brush_buildup = float(full["noise"]), float(full["buildup"])
