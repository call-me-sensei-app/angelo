# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed schemas, alloy SG tables & gem species specs for Angelo v3.0.0 Jewelry Studio (NO_NUMPY_OK)."""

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

JEWELRY_RING_PROP = "angelo_jewelry_ring_v1"
JEWELRY_GEM_PROP = "angelo_jewelry_gem_v1"
JEWELRY_SETTING_PROP = "angelo_jewelry_setting_v1"
WALL_THICKNESS_ATTR = "angelo_wall_thickness_mm"
THIN_WALL_RISK_ATTR = "angelo_thin_wall_risk"
HEATMAP_COLOR_ATTR = "Angelo_WallThickness_Heatmap"

RING_SIZE_SYSTEMS = ("US", "EU", "UK", "JP", "DIAMETER_MM")
RING_OPS = ("BUILD", "RESIZE")
SHANK_PROFILES = ("COMFORT_FIT", "D_SHAPE", "FLAT", "KNIFE_EDGE", "EURO_SHANK", "CATHEDRAL")
GEM_CUTS = (
    "ROUND_BRILLIANT", "PRINCESS", "OVAL", "EMERALD", "CUSHION",
    "PEAR", "MARQUISE", "ASSCHER", "BAGUETTE", "CABOCHON",
)
GEM_SPECIES = (
    "DIAMOND", "MOISSANITE", "RUBY", "SAPPHIRE", "EMERALD",
    "AMETHYST", "AQUAMARINE", "TOPAZ", "GARNET", "PEARL",
)
SETTING_OPS = ("SETUP_MILLIMETER_SCENE", "PRONG_HEAD", "BEZEL_SETTING", "PAVE_CURVE", "RING_ENGRAVE", "SEAT_CUT")
PAVE_MODES = ("AUTO", "HALO_AROUND_GEM", "RING_SHOULDERS", "ETERNITY_BAND", "CURVE")
PAVE_ORIENT_MODES = ("AUTO", "PLANE_NORMAL", "RADIAL_OUTWARD")
PREFLIGHT_OPS = ("PREFLIGHT_CHECK", "METAL_WEIGHT", "SPEC_REPORT", "EXPORT_CASTING", "THICKEN_THIN_WALLS")
REPORT_FORMATS = ("JSON", "CSV", "MARKDOWN", "ALL")
CAST_EXPORT_FORMATS = ("STL", "3MF")

# Precious-metal & casting densities (g/cm^3) from refiner tables + calibrated linear OpenPBR colors.
ALLOY_SPECS = {
    "GOLD_24K": {"label": "24K Yellow Gold (999)", "density": 19.32, "preset": "GOLD_18K_YELLOW", "color": [1.00, 0.78, 0.28, 1.0], "metalness": 1.0},
    "GOLD_22K": {"label": "22K Yellow Gold (916)", "density": 17.80, "preset": "GOLD_18K_YELLOW", "color": [0.99, 0.79, 0.34, 1.0], "metalness": 1.0},
    "GOLD_18K_YELLOW": {"label": "18K Yellow Gold (750)", "density": 15.58, "preset": "GOLD_18K_YELLOW", "color": [0.98, 0.78, 0.36, 1.0], "metalness": 1.0},
    "GOLD_18K_ROSE": {"label": "18K Rose Gold (750)", "density": 15.40, "preset": "GOLD_18K_ROSE", "color": [0.95, 0.65, 0.56, 1.0], "metalness": 1.0},
    "GOLD_18K_WHITE": {"label": "18K White Gold (750)", "density": 14.70, "preset": "GOLD_18K_WHITE", "color": [0.86, 0.85, 0.82, 1.0], "metalness": 1.0},
    "GOLD_14K_YELLOW": {"label": "14K Yellow Gold (585)", "density": 13.07, "preset": "GOLD_18K_YELLOW", "color": [0.95, 0.79, 0.44, 1.0], "metalness": 1.0},
    "GOLD_14K_ROSE": {"label": "14K Rose Gold (585)", "density": 13.05, "preset": "GOLD_18K_ROSE", "color": [0.94, 0.63, 0.52, 1.0], "metalness": 1.0},
    "GOLD_14K_WHITE": {"label": "14K White Gold (585)", "density": 12.60, "preset": "GOLD_18K_WHITE", "color": [0.84, 0.83, 0.80, 1.0], "metalness": 1.0},
    "GOLD_10K_YELLOW": {"label": "10K Yellow Gold (417)", "density": 11.57, "preset": "GOLD_18K_YELLOW", "color": [0.92, 0.79, 0.49, 1.0], "metalness": 1.0},
    "PLATINUM_950": {"label": "Platinum 950/Co (Pt950)", "density": 20.10, "preset": "PLATINUM_950", "color": [0.67, 0.64, 0.59, 1.0], "metalness": 1.0},
    "PLATINUM_950_RU": {"label": "Platinum 950/Ru (Pt950)", "density": 20.70, "preset": "PLATINUM_950", "color": [0.67, 0.64, 0.59, 1.0], "metalness": 1.0},
    "PALLADIUM_950": {"label": "Palladium 950 (Pd950)", "density": 12.00, "preset": "PLATINUM_950", "color": [0.74, 0.72, 0.68, 1.0], "metalness": 1.0},
    "SILVER_925": {"label": "Sterling Silver (925)", "density": 10.36, "preset": "STERLING_SILVER_925", "color": [0.94, 0.94, 0.93, 1.0], "metalness": 1.0},
    "SILVER_999": {"label": "Fine Silver (999)", "density": 10.49, "preset": "STERLING_SILVER_925", "color": [0.96, 0.96, 0.95, 1.0], "metalness": 1.0},
    "BRASS": {"label": "Jeweler Brass", "density": 8.50, "preset": "GOLD_18K_YELLOW", "color": [0.88, 0.72, 0.32, 1.0], "metalness": 1.0},
    "CASTABLE_WAX": {"label": "Castable Wax", "density": 1.00, "preset": "CUSTOM", "color": [0.10, 0.48, 0.46, 1.0], "metalness": 0.0, "roughness": 0.38},
    "CASTABLE_RESIN": {"label": "Castable Photopolymer Resin", "density": 1.15, "preset": "CUSTOM", "color": [0.22, 0.34, 0.68, 1.0], "metalness": 0.0, "roughness": 0.28},
}
ALLOY_KEYS = tuple(ALLOY_SPECS.keys())
ALLOY_NAMES = ALLOY_KEYS

# Gem species optical properties aligned to Blender 5.3.1 Principled BSDF dispersion sockets ([0,1], Abbe [9,91]).
GEM_SPECIES_SPECS = {
    "DIAMOND": {"label": "Diamond", "sg": 3.52, "ior": 2.417, "abbe": 55.3, "disp": 1.0, "color": [0.99, 0.99, 1.0, 1.0], "trans": 1.0, "abs_density": 0.0},
    "MOISSANITE": {"label": "Moissanite", "sg": 3.22, "ior": 2.65, "abbe": 24.0, "disp": 1.0, "color": [0.98, 0.99, 1.0, 1.0], "trans": 1.0, "abs_density": 0.0},
    "RUBY": {"label": "Ruby", "sg": 4.00, "ior": 1.77, "abbe": 72.2, "disp": 1.0, "color": [0.88, 0.06, 0.14, 1.0], "trans": 1.0, "abs_density": 420.0},
    "SAPPHIRE": {"label": "Sapphire", "sg": 4.00, "ior": 1.77, "abbe": 72.2, "disp": 1.0, "color": [0.08, 0.22, 0.88, 1.0], "trans": 1.0, "abs_density": 400.0},
    "EMERALD": {"label": "Emerald", "sg": 2.72, "ior": 1.58, "abbe": 56.0, "disp": 1.0, "color": [0.06, 0.66, 0.30, 1.0], "trans": 1.0, "abs_density": 360.0},
    "AMETHYST": {"label": "Amethyst", "sg": 2.65, "ior": 1.544, "abbe": 70.0, "disp": 1.0, "color": [0.56, 0.22, 0.86, 1.0], "trans": 1.0, "abs_density": 240.0},
    "AQUAMARINE": {"label": "Aquamarine", "sg": 2.70, "ior": 1.577, "abbe": 57.0, "disp": 1.0, "color": [0.58, 0.92, 0.96, 1.0], "trans": 1.0, "abs_density": 140.0},
    "TOPAZ": {"label": "Topaz", "sg": 3.53, "ior": 1.62, "abbe": 72.0, "disp": 1.0, "color": [0.96, 0.72, 0.26, 1.0], "trans": 1.0, "abs_density": 180.0},
    "GARNET": {"label": "Garnet", "sg": 4.05, "ior": 1.78, "abbe": 46.0, "disp": 1.0, "color": [0.68, 0.06, 0.10, 1.0], "trans": 1.0, "abs_density": 460.0},
    "PEARL": {"label": "Pearl", "sg": 2.71, "ior": 1.53, "abbe": 50.0, "disp": 0.0, "color": [0.96, 0.94, 0.91, 1.0], "trans": 0.0, "abs_density": 0.0},
}

SIZE_VALUE_FIELD = {"oneOf": [text(16), number(0.5, 90.0)], "default": "7"}

JEWELRY_RING_SCHEMA = obj({
    "operation": enum(RING_OPS, "BUILD"),
    "ring_name": nullable(text(64)),
    "alias": ALIAS,
    "target_ring": NULLABLE_POINTER,
    "crown_objects": dict(array(POINTER, 0, 32, []), uniqueItems=True),
    "lock_crown_seats": boolean(True),
    "size_system": enum(RING_SIZE_SYSTEMS, "US"),
    "size_value": SIZE_VALUE_FIELD,
    "profile": enum(SHANK_PROFILES, "COMFORT_FIT"),
    "width_top_mm": number(0.8, 25.0, 2.8),
    "width_bottom_mm": number(0.8, 25.0, 2.2),
    "thickness_top_mm": number(0.6, 12.0, 2.2),
    "thickness_bottom_mm": number(0.6, 12.0, 1.6),
    "cathedral_rise_mm": number(0.0, 12.0, 2.0),
    "ring_segments": integer(24, 256, 96),
    "profile_segments": integer(12, 64, 24),
    "alloy": enum(ALLOY_KEYS, "GOLD_18K_YELLOW"),
    "assign_material": boolean(True),
    "setup_mm_scene": boolean(False),
})

JEWELRY_GEM_SCHEMA = obj({
    "gem_name": nullable(text(64)),
    "alias": ALIAS,
    "cutter_alias": ALIAS,
    "host_ring": NULLABLE_POINTER,
    "seat_clearance_mm": number(-2.0, 6.0, 0.6),
    "cut": enum(GEM_CUTS, "ROUND_BRILLIANT"),
    "species": enum(GEM_SPECIES, "DIAMOND"),
    "size_mm": nullable(number(0.5, 30.0)),
    "length_mm": nullable(number(0.5, 40.0)),
    "carat": nullable(number(0.005, 50.0)),
    "location_mm": nullable(array(number(-500.0, 500.0), 3, 3)),
    "create_cutter": boolean(True),
    "cutter_clearance_mm": number(0.0, 0.4, 0.05),
    "light_hole_ratio": number(0.25, 0.88, 0.55),
    "assign_material": boolean(True),
})

JEWELRY_SETTING_SCHEMA = obj({
    "operation": enum(SETTING_OPS, "PRONG_HEAD"),
    "setting_name": nullable(text(64)),
    "alias": ALIAS,
    "gem_object": NULLABLE_POINTER,
    "host_object": NULLABLE_POINTER,
    "curve_object": NULLABLE_POINTER,
    "alloy": enum(ALLOY_KEYS, "GOLD_18K_YELLOW"),
    "prong_count": integer(3, 12, 4),
    "prong_diameter_mm": number(0.5, 3.0, 0.9),
    "prong_height_mm": number(0.6, 10.0, 2.4),
    "gallery_rail": boolean(True),
    "cut_gem_seats": boolean(False),
    "bezel_wall_mm": number(0.5, 3.0, 0.8),
    "bezel_taper_deg": number(0.0, 25.0, 8.0),
    "open_for_setting": boolean(True),
    "pave_mode": enum(PAVE_MODES, "AUTO"),
    "orientation_mode": enum(PAVE_ORIENT_MODES, "AUTO"),
    "halo_center_mm": nullable(array(number(-500.0, 500.0), 3, 3)),
    "gem_cut": enum(GEM_CUTS, "ROUND_BRILLIANT"),
    "gem_species": enum(GEM_SPECIES, "DIAMOND"),
    "start_gem_mm": number(0.6, 8.0, 1.5),
    "end_gem_mm": number(0.6, 8.0, 1.5),
    "gap_mm": number(0.08, 2.0, 0.20),
    "halo_radius_mm": number(2.0, 30.0, 8.8),
    "add_shared_prongs": boolean(True),
    "create_cutters": boolean(True),
    "engrave_text": text(64, "18K ANGELO"),
    "engrave_depth_mm": number(0.08, 1.5, 0.25),
    "engrave_font_mm": number(0.6, 6.0, 1.6),
    "engrave_inside": boolean(True),
    "engrave_recessed": boolean(True),
    "apply_boolean": boolean(True),
    "font_path": nullable(text(512)),
    "ring_diameter_mm": number(10.0, 30.0, 17.32),
}, required=("operation",))

JEWELRY_PREFLIGHT_SCHEMA = obj({
    "operation": enum(PREFLIGHT_OPS, "PREFLIGHT_CHECK"),
    "target_objects": dict(array(POINTER, 0, 64, []), uniqueItems=True),
    "alloy": enum(ALLOY_KEYS, "GOLD_18K_YELLOW"),
    "min_wall_mm": number(0.25, 4.0, 0.60),
    "overhang_deg": number(15.0, 75.0, 45.0),
    "shrinkage_pct": number(0.0, 10.0, 2.5),
    "create_heatmap": boolean(True),
    "boolean_union_metals": boolean(True),
    "report_format": enum(REPORT_FORMATS, "ALL"),
    "report_title": text(64, "Jewelry_Spec_Report"),
    "output_dir": nullable(text(512)),
    "filepath": nullable(text(512)),
    "export_format": enum(CAST_EXPORT_FORMATS, "STL"),
}, required=("operation",))

JEWELRY_SCHEMAS = {
    "jewelry_ring_build": JEWELRY_RING_SCHEMA,
    "jewelry_gem_build": JEWELRY_GEM_SCHEMA,
    "jewelry_setting_build": JEWELRY_SETTING_SCHEMA,
    "jewelry_preflight": JEWELRY_PREFLIGHT_SCHEMA,
}
JEWELRY_SCENE_KINDS = frozenset(JEWELRY_SCHEMAS.keys())
JEWELRY_MUTATIONS = {
    "jewelry_ring_build": ("scene", "object", "mesh", "materials"),
    "jewelry_gem_build": ("scene", "object", "mesh", "materials"),
    "jewelry_setting_build": ("scene", "object", "mesh", "modifiers", "materials"),
    "jewelry_preflight": ("scene", "object", "mesh", "materials"),
}
JEWELRY_GEOMETRY_KEEPS = frozenset(JEWELRY_SCHEMAS.keys())

JEWELRY_NOTES = {
    "jewelry_ring_build": (
        "jewelry_ring_build: upright XZ ring shank (bore along Y, crown at +Z; supports US/EU/UK/JP/DIAMETER_MM, "
        "6 castable profiles, RESIZE via target_ring, alias chaining, returns crown_outer_z_mm & size equivalents)."
    ),
    "jewelry_gem_build": (
        "jewelry_gem_build: 10 watertight gem cuts (girdle at Z=0, cabochon base Z=0) + boolean seat cutter; "
        "pass host_ring to auto-seat flush atop ring crown, alias/cutter_alias for same-program chaining, Cycles dispersion."
    ),
    "jewelry_setting_build": (
        "jewelry_setting_build: SETUP_MILLIMETER_SCENE, unioned castable PRONG_HEAD (cut-aware corners/V-tips), "
        "BEZEL_SETTING (open_for_setting), PAVE_CURVE (HALO_AROUND_GEM/RING_SHOULDERS/ETERNITY_BAND/CURVE), "
        "RING_ENGRAVE (conformed to shank + boolean), and SEAT_CUT (boolean gem cutter into host)."
    ),
    "jewelry_preflight": (
        "jewelry_preflight: castability audit (watertight, self-intersections, overhangs, inward-ray wall thickness + "
        "thin_spots + active viewport heatmap), 17-alloy & per-alloy weights, THICKEN_THIN_WALLS, BOM JSON/CSV/MD, "
        "and 1/(1-s) shrinkage STL/3MF export. Set render.engine='CYCLES' for gemstone spectral fire."
    ),
}


def jewelry_spec_rules():
    def _canon_ring(result, _raw):
        from .jewelry_math import ring_inner_diameter_mm
        p = result["parameters"]
        if p.get("operation") == "RESIZE" and not p.get("target_ring"):
            raise ValueError("jewelry_ring_build RESIZE requires target_ring")
        ring_inner_diameter_mm(p.get("size_system", "US"), p.get("size_value", "7"))

    def _canon_setting(result, _raw):
        p = result["parameters"]
        op = p["operation"]
        if op == "SEAT_CUT" and (not p.get("host_object") or not p.get("gem_object")):
            raise ValueError("jewelry_setting_build SEAT_CUT requires both host_object and gem_object")

    def _canon_preflight(result, _raw):
        p = result["parameters"]
        if p["operation"] == "EXPORT_CASTING":
            fp = p.get("filepath")
            if not fp:
                raise ValueError("jewelry_preflight EXPORT_CASTING requires filepath")
            low = str(fp).lower()
            fmt = str(p.get("export_format", "STL")).upper()
            if fmt == "STL" and not low.endswith(".stl"):
                raise ValueError("jewelry_preflight EXPORT_CASTING STL filepath must end with .stl")
            if fmt == "3MF" and not low.endswith(".3mf"):
                raise ValueError("jewelry_preflight EXPORT_CASTING 3MF filepath must end with .3mf")
        if p["operation"] == "THICKEN_THIN_WALLS" and not p.get("target_objects"):
            raise ValueError("jewelry_preflight THICKEN_THIN_WALLS requires target_objects")

    return {
        "jewelry_ring_build": _canon_ring,
        "jewelry_setting_build": _canon_setting,
        "jewelry_preflight": _canon_preflight,
    }


def jewelry_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    if kind not in JEWELRY_SCHEMAS:
        return []
    refs = []
    for k in ("target_ring", "host_ring", "gem_object", "host_object", "curve_object"):
        v = p.get(k)
        if isinstance(v, str) and v.strip():
            refs.append(v)
    for list_key in ("target_objects", "crown_objects"):
        for item in p.get(list_key) or ():
            if isinstance(item, str) and item.strip():
                refs.append(item)
    return refs
