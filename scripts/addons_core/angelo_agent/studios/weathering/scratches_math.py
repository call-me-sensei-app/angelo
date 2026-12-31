# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python math, presets, schema & double-angle EXR preconversion for Anisotropic Scratches (NO_NUMPY_OK)."""

from __future__ import annotations

import math

from ...action_schema_types import boolean, enum, integer, nullable, number, obj, text, vector
from ...ui_text import n_

SCRATCH_PATTERNS = (
    "FINE_WIPE",
    "BRUSHED_FINISH",
    "RANDOM_HANDLING",
    "CIRCULAR_POLISH",
    "TURNED_METAL",
)

SCRATCH_PRESET_NAMES = (
    "FINE_WIPE",
    "BRUSHED_FINISH",
    "RANDOM_HANDLING",
    "CIRCULAR_POLISH",
    "TURNED_METAL",
    "HEAVY_SCUFF",
    "CLEARCOAT_SWIRLS",
    "WIPED_GLASS",
)

SCRATCH_SOURCES = ("PROCEDURAL", "SCRATCH_RGB", "GLTF_ANISOTROPY")
SCRATCH_SURFACES = ("AUTO", "BASE", "COAT", "GLASS")
SCRATCH_COORDINATES = ("AUTO", "OBJECT", "REST", "UV", "RADIAL")
SCRATCH_FALLBACKS = ("REFUSE", "ALLOW_APPROXIMATION")
WEATHERING_EFFECT_TARGETS = ("ALL", "AGING", "SCRATCHES")

SCRATCH_PRESETS = {
    "FINE_WIPE": {
        "label": n_("Fine Wipe"),
        "swatch": (0.72, 0.76, 0.82),
        "pattern": "FINE_WIPE",
        "surface": "BASE",
        "amount": 0.45,
        "density": 0.45,
        "width_m": 0.00028,
        "length_m": 0.065,
        "direction_deg": 18.0,
        "spread": 0.35,
        "curvature": 0.25,
        "anisotropy": 0.90,
        "roughness": 0.18,
        "relief": 0.10,
    },
    "BRUSHED_FINISH": {
        "label": n_("Brushed Finish"),
        "swatch": (0.64, 0.67, 0.71),
        "pattern": "BRUSHED_FINISH",
        "surface": "BASE",
        "amount": 0.80,
        "density": 0.88,
        "width_m": 0.00032,
        "length_m": 0.085,
        "direction_deg": 0.0,
        "spread": 0.12,
        "curvature": 0.06,
        "anisotropy": 0.92,
        "roughness": 0.24,
        "relief": 0.14,
    },
    "RANDOM_HANDLING": {
        "label": n_("Random Handling"),
        "swatch": (0.56, 0.58, 0.62),
        "pattern": "RANDOM_HANDLING",
        "surface": "BASE",
        "amount": 0.55,
        "density": 0.62,
        "width_m": 0.00042,
        "length_m": 0.042,
        "direction_deg": 0.0,
        "spread": 0.95,
        "curvature": 0.30,
        "anisotropy": 0.88,
        "roughness": 0.26,
        "relief": 0.16,
    },
    "CIRCULAR_POLISH": {
        "label": n_("Circular Polish"),
        "swatch": (0.52, 0.60, 0.74),
        "pattern": "CIRCULAR_POLISH",
        "surface": "BASE",
        "amount": 0.65,
        "density": 0.72,
        "width_m": 0.00030,
        "length_m": 0.055,
        "direction_deg": 0.0,
        "spread": 0.60,
        "curvature": 0.75,
        "anisotropy": 0.94,
        "roughness": 0.19,
        "relief": 0.12,
    },
    "TURNED_METAL": {
        "label": n_("Turned Metal"),
        "swatch": (0.76, 0.72, 0.62),
        "pattern": "TURNED_METAL",
        "surface": "BASE",
        "amount": 0.85,
        "density": 0.92,
        "width_m": 0.00040,
        "length_m": 0.050,
        "direction_deg": 0.0,
        "spread": 0.05,
        "curvature": 0.0,
        "anisotropy": 0.95,
        "roughness": 0.22,
        "relief": 0.18,
    },
    "HEAVY_SCUFF": {
        "label": n_("Heavy Scuff"),
        "swatch": (0.45, 0.43, 0.40),
        "pattern": "RANDOM_HANDLING",
        "surface": "BASE",
        "amount": 0.75,
        "density": 0.78,
        "width_m": 0.00120,
        "length_m": 0.032,
        "direction_deg": 25.0,
        "spread": 0.80,
        "curvature": 0.40,
        "anisotropy": 0.82,
        "roughness": 0.38,
        "relief": 0.34,
    },
    "CLEARCOAT_SWIRLS": {
        "label": n_("Clearcoat Swirls"),
        "swatch": (0.68, 0.14, 0.16),
        "pattern": "CIRCULAR_POLISH",
        "surface": "COAT",
        "amount": 0.42,
        "density": 0.68,
        "width_m": 0.00024,
        "length_m": 0.050,
        "direction_deg": 0.0,
        "spread": 0.65,
        "curvature": 0.82,
        "anisotropy": 0.95,
        "roughness": 0.15,
        "relief": 0.08,
    },
    "WIPED_GLASS": {
        "label": n_("Wiped Glass"),
        "swatch": (0.76, 0.88, 0.94),
        "pattern": "FINE_WIPE",
        "surface": "GLASS",
        "amount": 0.32,
        "density": 0.38,
        "width_m": 0.00020,
        "length_m": 0.075,
        "direction_deg": 12.0,
        "spread": 0.42,
        "curvature": 0.28,
        "anisotropy": 0.92,
        "roughness": 0.14,
        "relief": 0.06,
    },
}

SCRATCHES_SCHEMA = obj(
    {
        "preset": enum(SCRATCH_PRESET_NAMES, "FINE_WIPE"),
        "source": enum(SCRATCH_SOURCES, "PROCEDURAL"),
        "surface": enum(SCRATCH_SURFACES, "AUTO"),
        "coordinates": enum(SCRATCH_COORDINATES, "AUTO"),
        "amount": nullable(number(0.0, 1.0)),
        "density": nullable(number(0.0, 1.0)),
        "width_m": nullable(number(0.00001, 0.05)),
        "length_m": nullable(number(0.0005, 2.0)),
        "direction_deg": nullable(number(-360.0, 360.0)),
        "spread": nullable(number(0.0, 1.0)),
        "curvature": nullable(number(0.0, 1.0)),
        "anisotropy": nullable(number(0.0, 1.0)),
        "roughness": nullable(number(0.01, 1.0)),
        "relief": nullable(number(0.0, 1.0)),
        "scale": nullable(number(0.001, 1000.0)),
        "image_source": nullable(text(256)),
        "uv_map": nullable(text(64)),
        "mask_layer": nullable(text(64)),
        "rotate_90": boolean(False),
        "preconvert_double_angle": boolean(True),
        "eevee_preview": boolean(True),
        "seed": nullable(integer(0, 100000)),
        "fallback": enum(SCRATCH_FALLBACKS, "REFUSE"),
    }
)


def principled_to_glossy_anisotropy(aniso_principled: float) -> float:
    """Convert Cycles Principled BSDF anisotropy in [0, 1] to equivalent Glossy BSDF anisotropy in [-1, 0].

    Cycles Principled widens alpha_x = r^2 / q and narrows alpha_y = r^2 * q with q = sqrt(1 - 0.9*A),
    whereas Glossy BSDF uses the opposite sign convention: for a < 0, alpha_x = r^2 / (1 + a),
    alpha_y = r^2 * (1 + a). Setting 1 + a = q => a = sqrt(1 - 0.9*A) - 1 matches both axes without a
    90-degree highlight flip.
    """
    a = max(0.0, min(1.0, float(aniso_principled)))
    if a <= 1e-7:
        return 0.0
    q = math.sqrt(max(1e-6, 1.0 - 0.9 * a))
    return max(-0.99, min(0.0, q - 1.0))


def cycles_principled_axes(roughness: float, anisotropy: float) -> tuple[float, float]:
    """Return Cycles Principled BSDF microfacet widths ``(alpha_x, alpha_y)``."""
    r = max(0.0, min(1.0, float(roughness)))
    a = max(0.0, min(1.0, float(anisotropy)))
    r2 = r * r
    if a <= 1e-7:
        return (r2, r2)
    q = math.sqrt(max(1e-6, 1.0 - 0.9 * a))
    return (min(1.0, r2 / q), min(1.0, r2 * q))


def cycles_to_gltf_anisotropy(roughness: float, anisotropy: float) -> tuple[float, float]:
    """Convert Cycles Principled ``(roughness, anisotropy)`` to exact glTF ``KHR_materials_anisotropy``
    ``(gltf_roughness, gltf_strength)`` preserving both microfacet roughness axes ``(alpha_x, alpha_y)``.

    glTF defines ``alpha_b = r_g^2`` and ``alpha_t = alpha_b + (1 - alpha_b) * s^2``.
    Solving against Cycles' ``(alpha_x, alpha_y)`` gives ``r_g = sqrt(alpha_y)`` and
    ``s = sqrt((alpha_x - alpha_y) / (1 - alpha_y))``.
    """
    alpha_x, alpha_y = cycles_principled_axes(roughness, anisotropy)
    r_g = math.sqrt(max(0.0, min(1.0, alpha_y)))
    denom = 1.0 - alpha_y
    if denom <= 1e-12 or alpha_x <= alpha_y + 1e-15:
        return (r_g, 0.0)
    s = math.sqrt(max(0.0, min(1.0, (alpha_x - alpha_y) / denom)))
    return (r_g, s)


def gltf_to_cycles_axes(gltf_roughness: float, gltf_strength: float) -> tuple[float, float]:
    """Evaluate glTF ``KHR_materials_anisotropy`` microfacet widths ``(alpha_t, alpha_b)`` for verification."""
    rg = max(0.0, min(1.0, float(gltf_roughness)))
    s = max(0.0, min(1.0, float(gltf_strength)))
    alpha_b = rg * rg
    alpha_t = alpha_b + (1.0 - alpha_b) * (s * s)
    return (alpha_t, alpha_b)


def encode_gltf_anisotropy_rgb(theta_rad: float, strength: float) -> tuple[float, float, float]:
    """Encode highlight-tangent angle ``theta_rad`` (radians in TBN) and glTF ``strength`` into RGB [0, 1]."""
    s = max(0.0, min(1.0, float(strength)))
    r = 0.5 + 0.5 * math.cos(float(theta_rad))
    g = 0.5 + 0.5 * math.sin(float(theta_rad))
    return (r, g, s)


def encode_double_angle(theta_rad: float) -> tuple[float, float]:
    """Encode axial orientation ``theta_rad`` into filter-safe double-angle ``(0.5+0.5*cos 2t, 0.5+0.5*sin 2t)``."""
    a2 = 2.0 * float(theta_rad)
    return (0.5 + 0.5 * math.cos(a2), 0.5 + 0.5 * math.sin(a2))


def decode_double_angle(r_norm: float, g_norm: float) -> tuple[float, float]:
    """Decode packed ``[0, 1]`` double-angle channels into ``(turn_0_1, coherence_0_1)``."""
    dx = 2.0 * float(r_norm) - 1.0
    dy = 2.0 * float(g_norm) - 1.0
    coh = min(1.0, math.hypot(dx, dy))
    if coh <= 1e-7:
        return (0.0, 0.0)
    theta = 0.5 * math.atan2(dy, dx)
    turn = (theta / (2.0 * math.pi)) % 1.0
    return (turn, coh)


def preconvert_scalar_rotation_rgb_to_double_angle(
    rgba_flat,
    width: int,
    height: int,
    *,
    rotate_90: bool = False,
):
    """Preconvert scalar-rotation RGB EXR buffer into filter-safe double-angle linear RGBA float buffer.

    Input layout (per pixel, linear float):
      - R: scalar anisotropic rotation in [0, 1] turns
      - G: scratch roughness in [0, 1]
      - B: depth order / coverage mask in [0, 1]

    Output layout (per pixel, linear float, safe for GPU bilinear & mipmap filtering):
      - R: 0.5 + 0.5 * cos(2 * theta)
      - G: 0.5 + 0.5 * sin(2 * theta)
      - B: scratch roughness clamped to [0.01, 1.0]
      - A: coverage mask clamped to [0.0, 1.0]
    """
    import numpy as np

    arr = np.asarray(rgba_flat, dtype=np.float32).reshape((int(height), int(width), 4))
    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=0.0)
    rot_turns = np.mod(arr[..., 0], 1.0)
    if rotate_90:
        rot_turns = np.mod(rot_turns + 0.25, 1.0)
    rough = np.clip(arr[..., 1], 0.01, 1.0)
    mask = np.clip(arr[..., 2], 0.0, 1.0)

    # Axial angle: 1 turn = 2*pi; double-angle eliminates 0.99 <-> 0.01 quarter-weight 90-deg wrap halos.
    a2 = (4.0 * math.pi) * rot_turns
    out = np.empty_like(arr)
    out[..., 0] = 0.5 + 0.5 * np.cos(a2)
    out[..., 1] = 0.5 + 0.5 * np.sin(a2)
    out[..., 2] = rough
    out[..., 3] = mask
    return out.ravel()


def resolve_scratch_config(raw: dict | None) -> dict:
    """Merge a ``scratches`` parameter dict with preset defaults and clamp to safe physical bounds."""
    src = dict(raw or {})
    preset = str(src.get("preset") or "FINE_WIPE").upper()
    if preset not in SCRATCH_PRESETS:
        preset = "FINE_WIPE"
    spec = SCRATCH_PRESETS[preset]

    def _f(key, lo, hi, default_key=None):
        val = src.get(key)
        if val is None:
            val = spec.get(default_key or key)
        return max(lo, min(hi, float(val)))

    surface = str(src.get("surface") or "AUTO").upper()
    if surface not in SCRATCH_SURFACES:
        surface = "AUTO"
    source = str(src.get("source") or "PROCEDURAL").upper()
    if source not in SCRATCH_SOURCES:
        source = "PROCEDURAL"
    coords = str(src.get("coordinates") or "AUTO").upper()
    if coords not in SCRATCH_COORDINATES:
        coords = "AUTO"
    fallback = str(src.get("fallback") or "REFUSE").upper()
    if fallback not in SCRATCH_FALLBACKS:
        fallback = "REFUSE"

    return {
        "preset": preset,
        "pattern": spec["pattern"],
        "source": source,
        "surface": surface,
        "preset_surface": spec["surface"],
        "coordinates": coords,
        "amount": _f("amount", 0.0, 1.0),
        "density": _f("density", 0.0, 1.0),
        "width_m": _f("width_m", 0.00001, 0.05),
        "length_m": _f("length_m", 0.0005, 2.0),
        "direction_deg": _f("direction_deg", -360.0, 360.0),
        "spread": _f("spread", 0.0, 1.0),
        "curvature": _f("curvature", 0.0, 1.0),
        "anisotropy": _f("anisotropy", 0.0, 1.0),
        "roughness": _f("roughness", 0.01, 1.0),
        "relief": _f("relief", 0.0, 1.0),
        "scale": max(0.001, min(1000.0, float(src["scale"]))) if src.get("scale") is not None else 1.0,
        "image_source": str(src["image_source"]).strip() if src.get("image_source") else None,
        "uv_map": str(src["uv_map"]).strip() if src.get("uv_map") else None,
        "mask_layer": str(src["mask_layer"]).strip() if src.get("mask_layer") else None,
        "rotate_90": bool(src.get("rotate_90", False)),
        "preconvert_double_angle": bool(src.get("preconvert_double_angle", True)),
        "eevee_preview": bool(src.get("eevee_preview", True)),
        "seed": max(0, min(100000, int(src["seed"]))) if src.get("seed") is not None else 7,
        "fallback": fallback,
    }


def validate_scratches_param(raw: dict | None) -> None:
    """Validate ``scratches`` sub-dictionary cross-field constraints (NO_NUMPY_OK)."""
    if raw is None:
        return
    if not isinstance(raw, dict):
        raise ValueError("VALIDATION: scratches must be an object/dict")
    preset = raw.get("preset")
    if preset is not None and str(preset).upper() not in SCRATCH_PRESET_NAMES:
        raise ValueError(f"VALIDATION: unknown scratches.preset '{preset}' (expected one of {SCRATCH_PRESET_NAMES})")
    source = str(raw.get("source") or "PROCEDURAL").upper()
    if source not in SCRATCH_SOURCES:
        raise ValueError(f"VALIDATION: unknown scratches.source '{source}' (expected one of {SCRATCH_SOURCES})")
    if source in {"SCRATCH_RGB", "GLTF_ANISOTROPY"} and not str(raw.get("image_source") or "").strip():
        raise ValueError(
            f"WT_MISSING_SCRATCH_IMAGE: scratches.source='{source}' requires scratches.image_source (loaded image name or path)"
        )
    surface = str(raw.get("surface") or "AUTO").upper()
    if surface not in SCRATCH_SURFACES:
        raise ValueError(f"VALIDATION: unknown scratches.surface '{surface}' (expected one of {SCRATCH_SURFACES})")
    coords = str(raw.get("coordinates") or "AUTO").upper()
    if coords not in SCRATCH_COORDINATES:
        raise ValueError(
            f"VALIDATION: unknown scratches.coordinates '{coords}' (expected one of {SCRATCH_COORDINATES})"
        )
    fallback = str(raw.get("fallback") or "REFUSE").upper()
    if fallback not in SCRATCH_FALLBACKS:
        raise ValueError(f"VALIDATION: unknown scratches.fallback '{fallback}' (expected one of {SCRATCH_FALLBACKS})")


ANGELO_SCRATCHES_SHADER_NODE_TYPE = {
    "TEX_ANGELO_SCRATCHES": (
        "ShaderNodeTexAngeloScratches",
        {
            "Vector": vector([0, 0, 0]),
            "Normal": vector([0, 0, 1]),
            "Reference Tangent": vector([0, 0, 0]),
            "Scale": number(0.001, 1000, 1.0),
            "Density": number(0, 1, 0.55),
            "Width": number(0.00001, 0.05, 0.00045),
            "Length": number(0.0005, 2.0, 0.045),
            "Direction": number(-6.2832, 6.2832, 0.0),
            "Spread": number(0, 1, 0.35),
            "Curvature": number(0, 1, 0.25),
            "Roughness": number(0.01, 1, 0.22),
            "Anisotropy": number(0, 1, 0.88),
            "Relief": number(0, 1, 0.15),
            "Seed": number(0, 10000, 1.0),
            "Min Footprint": number(0.00001, 0.1, 0.00005),
        },
        {"pattern": enum(SCRATCH_PATTERNS, "FINE_WIPE")},
        [
            "Mask", "Anisotropic", "Tangent", "Anisotropic Rotation",
            "Roughness", "Depth Order", "Normal", "Scratch Direction",
        ],
    ),
}

ANGELO_SCRATCHES_OFFLINE_NODES = {
    "ShaderNodeTexAngeloScratches": (
        "Angelo Scratches", "SHADER",
        [
            ("Vector", "Vector", "VECTOR", [0.0, 0.0, 0.0], False),
            ("Normal", "Normal", "VECTOR", [0.0, 0.0, 1.0], False),
            ("Reference Tangent", "Reference Tangent", "VECTOR", [0.0, 0.0, 0.0], False),
            ("Scale", "Scale", "VALUE", 1.0, False),
            ("Density", "Density", "VALUE", 0.55, False),
            ("Width", "Width", "VALUE", 0.00045, False),
            ("Length", "Length", "VALUE", 0.045, False),
            ("Direction", "Direction", "VALUE", 0.0, False),
            ("Spread", "Spread", "VALUE", 0.35, False),
            ("Curvature", "Curvature", "VALUE", 0.25, False),
            ("Roughness", "Roughness", "VALUE", 0.22, False),
            ("Anisotropy", "Anisotropy", "VALUE", 0.88, False),
            ("Relief", "Relief", "VALUE", 0.15, False),
            ("Seed", "Seed", "VALUE", 1.0, False),
        ],
        [
            ("Mask", "Mask", "VALUE"), ("Anisotropic", "Anisotropic", "VALUE"),
            ("Tangent", "Tangent", "VECTOR"), ("Anisotropic Rotation", "Anisotropic Rotation", "VALUE"),
            ("Roughness", "Roughness", "VALUE"), ("Depth Order", "Depth Order", "VALUE"),
            ("Normal", "Normal", "VECTOR"), ("Scratch Direction", "Scratch Direction", "VECTOR"),
        ],
        [("pattern", "ENUM", "FINE_WIPE", list(SCRATCH_PATTERNS))],
    ),
}


__all__ = (
    "ANGELO_SCRATCHES_OFFLINE_NODES",
    "ANGELO_SCRATCHES_SHADER_NODE_TYPE",
    "SCRATCHES_SCHEMA",
    "SCRATCH_COORDINATES",
    "SCRATCH_FALLBACKS",
    "SCRATCH_PATTERNS",
    "SCRATCH_PRESETS",
    "SCRATCH_PRESET_NAMES",
    "SCRATCH_SOURCES",
    "SCRATCH_SURFACES",
    "WEATHERING_EFFECT_TARGETS",
    "cycles_principled_axes",
    "cycles_to_gltf_anisotropy",
    "decode_double_angle",
    "encode_double_angle",
    "encode_gltf_anisotropy_rgb",
    "gltf_to_cycles_axes",
    "preconvert_scalar_rotation_rgb_to_double_angle",
    "principled_to_glossy_anisotropy",
    "resolve_scratch_config",
    "validate_scratches_param",
)
