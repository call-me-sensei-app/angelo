# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Authoritative single-source presets & enum maps for Angelo's native volumetric hair, beard, Cards v2 & XGen (NO_NUMPY_OK)."""

SOLVER_BACKENDS = ("AUTO", "NATIVE_VOLUMETRIC", "NUMPY_LEGACY")
GROOM_MODES = ("HEAD_HAIR", "FACIAL_HAIR")
GROOM_PRESETS = ("DRAFT", "STANDARD", "HIGH", "ULTRA")
HAIR_STYLE_PRESETS = ("DEFAULT", "FINE_ASIAN", "WAVY_WESTERN", "COARSE_CURLY", "ANIME_STYLIZED")
FACIAL_PRESETS = (
    "STUBBLE", "SCRUFFY", "SHORT_BEARD", "FULL_BEARD", "LONG_BEARD",
    "GOATEE", "MUSTACHE", "BROW_LASH",
)
FACIAL_TOPOLOGY_MODES = ("AUTO", "OPEN_SHELL", "CLOSED_VOLUME")
PARTING_MODES = ("AUTO", "CENTER", "LEFT", "RIGHT", "WHORL", "NONE")
FLOW_PRECISION_MODES = ("AUTO", "FAST", "STANDARD", "HIGH")
CARD_STYLES = ("AUTO", "STANDARD", "ANIME_BLADES", "REALISTIC_LAYERS")
HAIR_CARD_STUDIO_STYLES = ("STANDARD", "ANIME_BLADES", "REALISTIC_LAYERS")
XGEN_PROFILES = ("GUIDES", "INTERACTIVE")
XGEN_SCALE_MODES = ("SCENE_METERS_TO_CM", "RAW_CM", "GROOM_CALIBRATED", "CUSTOM")
PREFAB_SCALP_PRESETS = ("AUTO", "REALISTIC", "ANIME")

# Exact volumetric density tiers: Draft 8k, Standard 20k, High 42k, Ultra 64k.
GROOM_PRESET_SPECS = {
    "DRAFT": {"strand_count": 8000, "points_per_curve": 18, "gn_children": 2},
    "STANDARD": {"strand_count": 20000, "points_per_curve": 24, "gn_children": 2},
    "HIGH": {"strand_count": 42000, "points_per_curve": 28, "gn_children": 3},
    "ULTRA": {"strand_count": 64000, "points_per_curve": 32, "gn_children": 3},
}

# Physical hair-fiber & Principled Hair BSDF presets wired into both solver & materializer.
HAIR_STYLE_SPECS = {
    "DEFAULT": {
        "root_radius_mm": 0.108, "tip_radius_mm": 0.028, "volume_loft": 1.0,
        "roughness": 0.28, "radial_roughness": 0.34, "coat": 0.14, "ior": 1.55, "lock_variation": 0.25,
    },
    "FINE_ASIAN": {
        "root_radius_mm": 0.068, "tip_radius_mm": 0.016, "volume_loft": 0.92,
        "roughness": 0.21, "radial_roughness": 0.26, "coat": 0.24, "ior": 1.56, "lock_variation": 0.18,
    },
    "WAVY_WESTERN": {
        "root_radius_mm": 0.088, "tip_radius_mm": 0.022, "volume_loft": 1.08,
        "roughness": 0.29, "radial_roughness": 0.35, "coat": 0.16, "ior": 1.55, "lock_variation": 0.32,
    },
    "COARSE_CURLY": {
        "root_radius_mm": 0.125, "tip_radius_mm": 0.036, "volume_loft": 1.24,
        "roughness": 0.38, "radial_roughness": 0.46, "coat": 0.08, "ior": 1.54, "lock_variation": 0.45,
    },
    "ANIME_STYLIZED": {
        "root_radius_mm": 0.145, "tip_radius_mm": 0.030, "volume_loft": 1.15,
        "roughness": 0.24, "radial_roughness": 0.28, "coat": 0.28, "ior": 1.52, "lock_variation": 0.14,
    },
}

# Native facial preset IDs match MTG_FACIAL_PRESET_* (1=STUBBLE, 2=SHORT_BEARD, 3=FULL_BEARD, 4=LONG_BEARD).
FACIAL_PRESET_SPECS = {
    "STUBBLE": {"native": 1, "scales": (0.85, 1.05, 0.95), "clump": 0.36, "frizz": 0.24, "curl": 0.20, "feather": 0.85, "launch_deg": 24.0},
    "SCRUFFY": {"native": 2, "scales": (0.78, 0.88, 1.14), "clump": 0.74, "frizz": 0.38, "curl": 0.36, "feather": 0.90, "launch_deg": 28.0},
    "SHORT_BEARD": {"native": 2, "scales": (1.00, 1.00, 1.00), "clump": 0.52, "frizz": 0.28, "curl": 0.32, "feather": 0.80, "launch_deg": 22.0},
    "FULL_BEARD": {"native": 3, "scales": (1.05, 1.10, 1.02), "clump": 0.56, "frizz": 0.30, "curl": 0.35, "feather": 0.78, "launch_deg": 20.0},
    "LONG_BEARD": {"native": 4, "scales": (1.15, 1.12, 1.05), "clump": 0.62, "frizz": 0.32, "curl": 0.40, "feather": 0.74, "launch_deg": 18.0},
    "GOATEE": {"native": 3, "scales": (0.90, 1.15, 1.00), "clump": 0.64, "frizz": 0.24, "curl": 0.28, "feather": 0.70, "launch_deg": 20.0},
    "MUSTACHE": {"native": 2, "scales": (0.82, 1.25, 0.94), "clump": 0.58, "frizz": 0.20, "curl": 0.24, "feather": 0.72, "launch_deg": 16.0},
    "BROW_LASH": {"native": 1, "scales": (0.65, 1.15, 0.72), "clump": 0.32, "frizz": 0.10, "curl": 0.14, "feather": 0.88, "launch_deg": 12.0},
}

FRONT_AXIS_MAP = {
    "AUTO": 0, "+X": 1, "POS_X": 1, "-X": 2, "NEG_X": 2, "+Y": 3, "POS_Y": 3, "-Y": 4, "NEG_Y": 4,
}
FACIAL_AXIS_MAP = {
    **FRONT_AXIS_MAP, "+Z": 5, "POS_Z": 5, "-Z": 6, "NEG_Z": 6,
}
# Exact MTG_PART_* mapping: 0=AUTO, 1=CENTER, 2=LEFT, 3=RIGHT, 4=WHORL (no linear part).
PARTING_MODE_MAP = {"AUTO": 0, "CENTER": 1, "LEFT": 2, "RIGHT": 3, "WHORL": 4, "NONE": 4}
# Exact MTG_FLOW_* mapping: 0=AUTO, 1=COARSE (FAST), 2=STANDARD, 3=FINE (HIGH).
FLOW_PRECISION_MAP = {"AUTO": 0, "FAST": 1, "STANDARD": 2, "HIGH": 3}

LAYER_PALETTE_RGBA = (
    (0.45, 0.78, 0.94, 1.0),  # BASE / undercoat
    (0.97, 0.85, 0.51, 1.0),  # BODY / structural
    (0.90, 0.58, 0.76, 1.0),  # BREAKUP / wisps
    (0.60, 0.84, 0.65, 1.0),  # LINING / scalp strips
)


def resolve_front_axis(value):
    key = str(value or "AUTO").strip().upper()
    if key not in FRONT_AXIS_MAP:
        raise ValueError(f"Unsupported facing_axis: {value!r}")
    return int(FRONT_AXIS_MAP[key])


def resolve_facial_axis(value, default=0):
    raw = str(value or "").strip().upper()
    if not raw:
        return int(default)
    if raw not in FACIAL_AXIS_MAP:
        raise ValueError(f"Unsupported facial axis: {value!r}")
    return int(FACIAL_AXIS_MAP[raw])


def resolve_parting_mode(value):
    key = str(value or "AUTO").strip().upper()
    if key not in PARTING_MODE_MAP:
        raise ValueError(f"Unsupported parting_mode: {value!r}")
    return int(PARTING_MODE_MAP[key])


def resolve_flow_precision(value):
    key = str(value or "AUTO").strip().upper()
    if key not in FLOW_PRECISION_MAP:
        raise ValueError(f"Unsupported flow_precision: {value!r}")
    return int(FLOW_PRECISION_MAP[key])


def resolve_groom_preset(value):
    if value is None or str(value).strip() == "":
        return None
    key = str(value).strip().upper()
    if key not in GROOM_PRESET_SPECS:
        raise ValueError(f"Unsupported groom_preset: {value!r}; expected one of {GROOM_PRESETS}")
    return key, GROOM_PRESET_SPECS[key]


def resolve_hair_style_preset(value):
    key = str(value or "DEFAULT").strip().upper()
    if key not in HAIR_STYLE_SPECS:
        raise ValueError(f"Unsupported hair_style_preset: {value!r}; expected one of {HAIR_STYLE_PRESETS}")
    return key, HAIR_STYLE_SPECS[key]


def resolve_facial_preset(value):
    key = str(value or "SHORT_BEARD").strip().upper()
    if key not in FACIAL_PRESET_SPECS:
        raise ValueError(f"Unsupported facial_preset: {value!r}; expected one of {FACIAL_PRESETS}")
    return key, FACIAL_PRESET_SPECS[key]


# Exact native facial defaults matching intern/angelo_anyhair/src/facial_hair.cpp:1024-1030:
# native preset id -> (guide_count, render_count, controls_per_curve).
NATIVE_FACIAL_DEFAULTS = {
    1: (600, 38000, 5),
    2: (850, 32000, 9),
    3: (950, 34000, 11),
    4: (1050, 34000, 15),
}


def native_only_reason(params):
    """Return a short reason string if ``params`` requests a capability only native AnyHair provides."""
    if params.get("groom_preset"):
        return f"groom_preset={params['groom_preset']!r}"
    if str(params.get("groom_mode") or "HEAD_HAIR").upper() == "FACIAL_HAIR":
        return "groom_mode='FACIAL_HAIR'"
    if str(params.get("card_style") or "AUTO").upper() in ("ANIME_BLADES", "REALISTIC_LAYERS"):
        return f"card_style={params['card_style']!r}"
    if str(params.get("parting_mode") or "AUTO").upper() != "AUTO":
        return f"parting_mode={params['parting_mode']!r}"
    if str(params.get("flow_precision") or "AUTO").upper() != "AUTO":
        return f"flow_precision={params['flow_precision']!r}"
    if str(params.get("hair_style_preset") or "DEFAULT").upper() != "DEFAULT":
        return f"hair_style_preset={params['hair_style_preset']!r}"
    if params.get("export_xgen_path"):
        return "export_xgen_path"
    if params.get("under_scalp_root_cap"):
        return "under_scalp_root_cap"
    sc = params.get("strand_count")
    if sc is not None and int(sc) > 4096:
        return f"strand_count={int(sc)}"
    return ""


def estimate_mesh_to_hair_counts(params, *, native_available=True):
    """Single-source backend routing & conservative point/byte estimate for ``mesh_to_hair_groom``."""
    be = str(params.get("solver_backend") or "AUTO").upper()
    gmode = str(params.get("groom_mode") or "HEAD_HAIR").upper()
    out_mode = str(params.get("output_mode") or "CURVES").upper()
    native_req = native_only_reason(params)
    is_native = (be == "NATIVE_VOLUMETRIC") or (be == "AUTO" and bool(native_req) and bool(native_available))
    if out_mode == "HAIR_CARDS":
        tb = max(1000, min(120000, int(params.get("card_triangle_budget", 16000))))
        return {
            "is_native": is_native, "native_reason": native_req, "output_mode": out_mode,
            "groom_mode": gmode, "curves": 0, "guides": 0, "points_per_curve": 0,
            "total_points": 0, "triangle_budget": tb, "estimated_bytes": 0,
        }
    raw_sc, raw_pt = params.get("strand_count"), params.get("segments_per_strand")
    if is_native and gmode == "FACIAL_HAIR":
        fp = FACIAL_PRESET_SPECS.get(str(params.get("facial_preset") or "SHORT_BEARD").upper(), FACIAL_PRESET_SPECS["SHORT_BEARD"])
        guides, def_render, def_pts = NATIVE_FACIAL_DEFAULTS.get(int(fp["native"]), (850, 32000, 9))
        density_mul = float(fp["scales"][1])
        base_render = int(raw_sc) if raw_sc is not None else def_render
        eff_render = max(1, int(round(float(base_render) * density_mul)))
        curves = eff_render + guides
        pts = max(4, min(48, int(raw_pt) if raw_pt is not None else def_pts))
    elif is_native:
        gp = GROOM_PRESET_SPECS.get(str(params.get("groom_preset") or "").upper())
        def_sc = int(gp["strand_count"]) if gp else 20000
        def_pt = int(gp["points_per_curve"]) if gp else 24
        guides = 0
        curves = max(16, min(68000, int(raw_sc) if raw_sc is not None else def_sc))
        pts = max(4, min(48, int(raw_pt) if raw_pt is not None else def_pt))
    else:
        guides = 0
        curves = max(16, min(4096, int(raw_sc) if raw_sc is not None else 384))
        pts = max(4, min(48, int(raw_pt) if raw_pt is not None else 12))
    total_pts = int(curves) * int(pts)
    # 64 B/point (position, radius, groom_width, groom_color, clump_offset, allowances, ao, bind_u) + 96 B/curve.
    est_bytes = total_pts * 64 + int(curves) * 96 + 4
    return {
        "is_native": is_native, "native_reason": native_req, "output_mode": out_mode,
        "groom_mode": gmode, "curves": int(curves), "guides": int(guides), "points_per_curve": int(pts),
        "total_points": int(total_pts), "triangle_budget": 0, "estimated_bytes": int(est_bytes),
    }
