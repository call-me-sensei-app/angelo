# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts, presets & validators for Angelo v4.1.0 Parametric Character Pipeline (NO_NUMPY_OK).

Covers all 4 clean-room tracks without adding any net-new top-level MCP verbs or floating cards:
1. Live Coupled Character Parameter Graph & Millimeter Cross-Section Spec (``char_proportion_sculpt`` / ``char_measure``)
2. Art-Traced Parametric 2D Face Curves & Idol Iris/Pupil Shapes (``anime_eye_kit``)
3. Co-Parameterized Multi-Tier Pleated Bell Skirts & Costume Haberdashery Trims (``garment_*``)
4. One-Click Radial Skirt, Coat-Tail & Ribbon Secondary Bone Chains + Thigh Colliders (``rig_anim_studio_ops``)
"""

import math

from ... import read_only
from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text
from ...ui_text import n_

# ---------------------------------------------------------------------------
# Shared Metadata Keys
# ---------------------------------------------------------------------------

CHAR_RECIPE_PROP = "angelo_char_recipe_v1"
CHAR_BASE_KEY = "_Angelo_ParamBase"
CHAR_ANCHOR_PROP = "angelo_bary_anchor_v1"
COSTUME_TRIM_META_PROP = "angelo_costume_trim_v1"
MULTITIER_SKIRT_META_PROP = "angelo_multitier_skirt_v1"
SECONDARY_CHAIN_META_PROP = "angelo_secondary_chains_v1"
SECONDARY_CHAIN_BONE_PREFIX = "Angelo_Sec_"
SECONDARY_COLLIDER_PROP = "angelo_secondary_colliders_v1"

# ---------------------------------------------------------------------------
# Track 1 — Coupled Character Parameter Graph & Cross-Section Spec
# ---------------------------------------------------------------------------

CROSS_SECTION_ZONES = ("HEAD", "NECK", "TORSO", "ARM_L", "ARM_R", "LEG_L", "LEG_R")

CROSS_SECTION_ROW_SCHEMA = obj({
    "z_ratio": number(0.0, 1.0),
    "width_mm": number(4.0, 900.0),
    "depth_mm": number(4.0, 700.0),
    "center_x_mm": number(-1500.0, 1500.0, 0.0),
    "center_y_mm": number(-1500.0, 1500.0, 0.0),
    "zone": enum(CROSS_SECTION_ZONES, "TORSO"),
}, required=("z_ratio", "width_mm", "depth_mm"))

MAX_CROSS_SECTION_ROWS = 400

# ---------------------------------------------------------------------------
# Track 2 — Art-Traced Parametric 2D Face Curves
# ---------------------------------------------------------------------------

FACE_CURVE_ROLES = (
    "UPPER_LASH",
    "LOWER_LASH",
    "CREASE",
    "BROW",
    "MOUTH",
    "NOSE_LINE",
    "IRIS_RING",
    "PUPIL_STAR",
    "BLUSH_ARC",
)

FACE_CURVE_PRESETS = ("NONE", "IDOL_STAR", "SHARP_CAT", "SOFT_SHOJO", "COOL_ALMOND")
PUPIL_SHAPES = ("CIRCLE", "STAR", "HEART", "DIAMOND")

_RGBA = lambda default: array(number(0.0, 1.0), 4, 4, default)  # noqa: E731

FACE_CURVE_ITEM_SCHEMA = obj({
    "role": enum(FACE_CURVE_ROLES, "UPPER_LASH"),
    "points_mm": array(array(number(-200.0, 200.0), 2, 2), 2, 48),
    "width_mm": number(0.2, 25.0, 2.2),
    "taper": number(0.0, 1.0, 0.72),
    "depth_mm": number(0.2, 8.0, 1.4),
    "offset_mm": number(0.2, 12.0, 1.8),
    "mirror_x": boolean(True),
    "color": nullable(array(number(0.0, 1.0), 4, 4)),
}, required=("role", "points_mm"))


def generate_face_curve_preset(preset_name, eye_scale=1.0):
    """Return canonical art-traced millimeter 2D face curves (head-center local X/Z mm) for ``preset_name``."""
    key = str(preset_name or "NONE").strip().upper()
    if key == "NONE":
        return []
    s = max(0.6, min(1.5, float(eye_scale or 1.0)))
    if key == "IDOL_STAR":
        return [
            {"role": "UPPER_LASH", "mirror_x": True, "width_mm": 3.4 * s, "taper": 0.78, "depth_mm": 1.6, "offset_mm": 2.6,
             "points_mm": [[15.0 * s, -4.0 * s], [22.0 * s, 4.5 * s], [33.0 * s, 8.5 * s], [45.0 * s, 6.2 * s], [53.0 * s, 2.0 * s]]},
            {"role": "LOWER_LASH", "mirror_x": True, "width_mm": 1.4 * s, "taper": 0.80, "depth_mm": 1.0, "offset_mm": 2.2,
             "points_mm": [[18.0 * s, -12.5 * s], [32.0 * s, -14.2 * s], [47.0 * s, -11.0 * s]]},
            {"role": "CREASE", "mirror_x": True, "width_mm": 1.0 * s, "taper": 0.85, "depth_mm": 0.7, "offset_mm": 1.9,
             "points_mm": [[19.0 * s, 9.0 * s], [33.0 * s, 13.8 * s], [47.0 * s, 11.2 * s]]},
            {"role": "BROW", "mirror_x": True, "width_mm": 2.0 * s, "taper": 0.75, "depth_mm": 1.1, "offset_mm": 2.4,
             "points_mm": [[13.5 * s, 18.5 * s], [30.0 * s, 22.8 * s], [48.0 * s, 19.5 * s]]},
            {"role": "NOSE_LINE", "mirror_x": False, "width_mm": 1.1, "taper": 0.85, "depth_mm": 0.6, "offset_mm": 1.6,
             "points_mm": [[0.0, -18.0], [1.2, -23.5], [0.0, -25.0]]},
            {"role": "MOUTH", "mirror_x": False, "width_mm": 1.5, "taper": 0.82, "depth_mm": 0.9, "offset_mm": 1.8,
             "points_mm": [[-13.5, -39.5], [-6.0, -42.5], [0.0, -43.0], [6.0, -42.5], [13.5, -39.5]]},
        ]
    if key == "SHARP_CAT":
        return [
            {"role": "UPPER_LASH", "mirror_x": True, "width_mm": 3.8 * s, "taper": 0.82, "depth_mm": 1.7, "offset_mm": 2.6,
             "points_mm": [[14.5 * s, -6.0 * s], [26.0 * s, 3.0 * s], [41.0 * s, 7.5 * s], [55.0 * s, 10.5 * s]]},
            {"role": "LOWER_LASH", "mirror_x": True, "width_mm": 1.5 * s, "taper": 0.78, "depth_mm": 1.0, "offset_mm": 2.2,
             "points_mm": [[18.0 * s, -11.0 * s], [34.0 * s, -11.5 * s], [50.0 * s, -6.5 * s]]},
            {"role": "BROW", "mirror_x": True, "width_mm": 2.2 * s, "taper": 0.75, "depth_mm": 1.1, "offset_mm": 2.4,
             "points_mm": [[13.0 * s, 16.5 * s], [31.0 * s, 21.5 * s], [50.0 * s, 24.0 * s]]},
            {"role": "MOUTH", "mirror_x": False, "width_mm": 1.4, "taper": 0.80, "depth_mm": 0.8, "offset_mm": 1.8,
             "points_mm": [[-12.0, -40.5], [0.0, -41.5], [12.0, -39.0]]},
        ]
    if key == "SOFT_SHOJO":
        return [
            {"role": "UPPER_LASH", "mirror_x": True, "width_mm": 3.0 * s, "taper": 0.72, "depth_mm": 1.4, "offset_mm": 2.5,
             "points_mm": [[15.0 * s, -2.5 * s], [26.0 * s, 7.0 * s], [39.0 * s, 8.2 * s], [50.0 * s, 0.5 * s]]},
            {"role": "LOWER_LASH", "mirror_x": True, "width_mm": 1.2 * s, "taper": 0.82, "depth_mm": 0.9, "offset_mm": 2.1,
             "points_mm": [[18.5 * s, -13.5 * s], [33.0 * s, -15.5 * s], [46.5 * s, -12.5 * s]]},
            {"role": "BROW", "mirror_x": True, "width_mm": 1.8 * s, "taper": 0.75, "depth_mm": 1.0, "offset_mm": 2.3,
             "points_mm": [[14.0 * s, 19.5 * s], [31.0 * s, 22.0 * s], [47.0 * s, 17.5 * s]]},
            {"role": "MOUTH", "mirror_x": False, "width_mm": 1.4, "taper": 0.85, "depth_mm": 0.8, "offset_mm": 1.8,
             "points_mm": [[-11.0, -40.5], [-4.5, -42.5], [0.0, -42.8], [4.5, -42.5], [11.0, -40.5]]},
        ]
    # COOL_ALMOND
    return [
        {"role": "UPPER_LASH", "mirror_x": True, "width_mm": 3.1 * s, "taper": 0.76, "depth_mm": 1.5, "offset_mm": 2.5,
         "points_mm": [[15.5 * s, -3.5 * s], [28.0 * s, 4.0 * s], [42.0 * s, 5.2 * s], [52.0 * s, 1.5 * s]]},
        {"role": "BROW", "mirror_x": True, "width_mm": 2.1 * s, "taper": 0.72, "depth_mm": 1.1, "offset_mm": 2.3,
         "points_mm": [[13.5 * s, 17.5 * s], [31.5 * s, 19.5 * s], [49.0 * s, 18.0 * s]]},
        {"role": "MOUTH", "mirror_x": False, "width_mm": 1.3, "taper": 0.80, "depth_mm": 0.8, "offset_mm": 1.8,
         "points_mm": [[-11.5, -41.0], [0.0, -41.2], [11.5, -41.0]]},
    ]


# ---------------------------------------------------------------------------
# Track 3 — Multi-Tier Coaxial Pleated Bell Skirts & Costume Haberdashery Trims
# ---------------------------------------------------------------------------

TIER_PRESETS = ("NONE", "IDOL_4_TIER", "PETTICOAT_2_TIER", "GOTHIC_3_TIER", "ASYMMETRIC_PEPLUM")
TIER_PRESET_CHOICES = (
    ("NONE", n_("Single Layer")),
    ("IDOL_4_TIER", n_("Idol 4-Tier Bell")),
    ("PETTICOAT_2_TIER", n_("2-Tier Petticoat + Skirt")),
    ("GOTHIC_3_TIER", n_("Gothic 3-Tier Ruffle")),
    ("ASYMMETRIC_PEPLUM", n_("Asymmetric Peplum Over-Tier")),
)

# Each tier: (name, length_scale, radial_rank, pleat_style, pleat_mult, depth_ratio, flare_scale, arc_deg, default_rgba)
TIER_PRESET_DEFS = read_only.frozen({
    "IDOL_4_TIER": (
        ("Petticoat_Inner", 1.06, 0, "ACCORDION", 1.5, 0.42, 0.90, 360.0, (0.98, 0.96, 0.99, 1.0)),
        ("Ruffle_Mid", 1.00, 1, "BOX", 1.25, 0.55, 1.02, 360.0, (0.88, 0.22, 0.56, 1.0)),
        ("Overskirt_Pleat", 0.91, 2, "KNIFE", 1.0, 0.68, 1.12, 360.0, (0.28, 0.16, 0.48, 1.0)),
        ("Peplum_Flap", 0.52, 3, "KNIFE", 0.75, 0.52, 1.24, 210.0, (0.94, 0.42, 0.68, 1.0)),
    ),
    "PETTICOAT_2_TIER": (
        ("Petticoat_Inner", 1.05, 0, "ACCORDION", 1.5, 0.40, 0.92, 360.0, (0.98, 0.97, 0.99, 1.0)),
        ("Overskirt_Outer", 0.96, 1, "KNIFE", 1.0, 0.68, 1.08, 360.0, (0.16, 0.20, 0.38, 1.0)),
    ),
    "GOTHIC_3_TIER": (
        ("Undershirt_Lace", 1.08, 0, "ACCORDION", 1.6, 0.44, 0.95, 360.0, (0.95, 0.94, 0.96, 1.0)),
        ("Mid_Box_Tier", 0.88, 1, "BOX", 1.15, 0.62, 1.10, 360.0, (0.36, 0.10, 0.18, 1.0)),
        ("Top_Peplum", 0.56, 2, "INVERTED_BOX", 1.0, 0.58, 1.22, 360.0, (0.10, 0.09, 0.13, 1.0)),
    ),
    "ASYMMETRIC_PEPLUM": (
        ("Base_Pleat_Skirt", 1.00, 0, "KNIFE", 1.0, 0.68, 1.00, 360.0, (0.20, 0.22, 0.42, 1.0)),
        ("Side_Peplum_Wing", 0.58, 1, "KNIFE", 0.8, 0.52, 1.22, 195.0, (0.92, 0.38, 0.62, 1.0)),
    ),
})


def resolve_skirt_tiers(tier_preset="NONE", tier_count=None, pleat_count=12, pleat_style="KNIFE", tier_colors=None):
    """Return ordered inner-to-outer tier specs for multi-tier coaxial bell skirts."""
    preset = str(tier_preset or "NONE").strip().upper()
    if preset not in TIER_PRESETS:
        raise ValueError(f"Unknown tier_preset {tier_preset!r}; expected one of {', '.join(TIER_PRESETS)}")
    base_pleats = max(4, min(32, int(pleat_count or 12)))
    if preset != "NONE":
        defs = list(TIER_PRESET_DEFS[preset])
        if tier_count is not None:
            defs = defs[:max(1, min(len(defs), int(tier_count)))]
    elif tier_count is not None and int(tier_count) > 1:
        n_t = max(2, min(5, int(tier_count)))
        palette = (
            (0.97, 0.96, 0.99, 1.0),
            (0.86, 0.24, 0.54, 1.0),
            (0.24, 0.18, 0.46, 1.0),
            (0.92, 0.78, 0.34, 1.0),
            (0.18, 0.24, 0.40, 1.0),
        )
        st_name = str(pleat_style or "KNIFE").upper()
        if st_name == "AUTO":
            st_name = "KNIFE"
        defs = [
            (
                f"Tier_{i + 1}",
                round(1.06 - 0.14 * i, 3),
                i,
                "ACCORDION" if i == 0 else st_name,
                1.35 if i == 0 else 1.0,
                0.45 if i == 0 else 0.65,
                round(0.92 + 0.10 * i, 3),
                360.0,
                palette[i % len(palette)],
            )
            for i in range(n_t)
        ]
    else:
        return []

    out = []
    colors = list(tier_colors or ())
    for idx, (name, l_sc, rank, p_st, p_mul, d_rat, fl_sc, arc_deg, def_col) in enumerate(defs):
        col = tuple(float(c) for c in colors[idx][:4]) if idx < len(colors) else def_col
        out.append({
            "index": idx,
            "name": name,
            "length_scale": float(l_sc),
            "radial_rank": int(rank),
            "pleat_style": str(p_st),
            "pleat_count": max(4, min(32, int(round(base_pleats * float(p_mul))))),
            "pleat_depth_ratio": float(d_rat),
            "flare_scale": float(fl_sc),
            "arc_deg": float(arc_deg),
            "color": col,
        })
    return out


COSTUME_TRIM_KINDS = ("RIBBON_BOW", "BRAIDED_CORD", "EPAULETTE_FRINGE", "LACE_RUFFLE", "STAR_ORNAMENT")
COSTUME_TRIM_CHOICES = (
    ("RIBBON_BOW", n_("Ribbon Bow & Tails")),
    ("BRAIDED_CORD", n_("Twisted Braided Cords")),
    ("EPAULETTE_FRINGE", n_("Epaulettes & Fringe")),
    ("LACE_RUFFLE", n_("Pleated Lace Ruffle")),
    ("STAR_ORNAMENT", n_("Star Pin / Tiara Ornament")),
)

TRIM_ANCHOR_ZONES = (
    "CHEST_CENTER",
    "BACK_WAIST",
    "SHOULDERS",
    "CUFFS",
    "HEM",
    "COLLAR",
    "HAIR_SIDE",
    "HAIR_CROWN",
    "CUSTOM_POINT",
)
TRIM_ZONE_CHOICES = (
    ("CHEST_CENTER", n_("Chest Center")),
    ("BACK_WAIST", n_("Back Waist")),
    ("SHOULDERS", n_("Shoulders (L+R)")),
    ("CUFFS", n_("Sleeve Cuffs (L+R)")),
    ("HEM", n_("Skirt / Jacket Hem")),
    ("COLLAR", n_("Collar Front")),
    ("HAIR_SIDE", n_("Hair Side Pin")),
    ("HAIR_CROWN", n_("Hair Crown / Tiara")),
    ("CUSTOM_POINT", n_("Custom Point")),
)

# ---------------------------------------------------------------------------
# Track 4 — Radial Skirt, Coat-Tail & Ribbon Secondary Spring-Bone Chains
# ---------------------------------------------------------------------------

SECONDARY_CHAIN_LAYOUTS = ("AUTO", "RADIAL_SKIRT", "COAT_TAIL", "RIBBON_TAILS", "HAIR_PONYTAIL")
SECONDARY_CHAIN_LAYOUT_CHOICES = (
    ("AUTO", n_("Auto Detect")),
    ("RADIAL_SKIRT", n_("Radial Skirt Ring")),
    ("COAT_TAIL", n_("Rear Coat Tails")),
    ("RIBBON_TAILS", n_("Ribbon / Bow Tails")),
    ("HAIR_PONYTAIL", n_("Hair Ponytail Chain")),
)

SECONDARY_SPRING_PRESETS = read_only.frozen({
    "CRISP_PLEAT": {"stiffness": 1.35, "drag": 0.42, "gravity_power": 0.22, "hit_radius_m": 0.022},
    "FLOWING_SILK": {"stiffness": 0.65, "drag": 0.30, "gravity_power": 0.35, "hit_radius_m": 0.018},
    "HEAVY_COAT": {"stiffness": 1.80, "drag": 0.55, "gravity_power": 0.40, "hit_radius_m": 0.028},
    "BOUNCY_IDOL": {"stiffness": 1.05, "drag": 0.26, "gravity_power": 0.25, "hit_radius_m": 0.020},
})
SECONDARY_SPRING_PRESET_NAMES = tuple(SECONDARY_SPRING_PRESETS.keys())


def build_spring_export_descriptors(armature_name, layout, chains, colliders, spring_preset="BOUNCY_IDOL"):
    """Build spec-aligned VRM 1.0 + VRChat + Godot + UE5 secondary spring descriptors (NO_NUMPY_OK)."""
    sp = SECONDARY_SPRING_PRESETS.get(str(spring_preset or "BOUNCY_IDOL").upper(), SECONDARY_SPRING_PRESETS["BOUNCY_IDOL"])
    stiff = float(sp["stiffness"])
    drag = float(sp["drag"])
    grav = float(sp["gravity_power"])
    rad = float(sp["hit_radius_m"])

    # Deduplicate colliderGroups & format canonical VRM 1.0 Y-up capsule shapes.
    vrm_colliders = []
    group_to_idx = {}
    collider_groups = []
    for c in colliders:
        off = list(c.get("offset_vrm1") or c.get("offset_head") or [0.0, 0.0, 0.0])[:3]
        tail = list(c.get("tail_vrm1") or c.get("offset_tail") or [0.0, -0.25, 0.0])[:3]
        c_idx = len(vrm_colliders)
        vrm_colliders.append({
            "node_bone": c.get("bone", ""),
            "shape": {"capsule": {"offset": off, "tail": tail, "radius": float(c.get("radius_m", 0.068))}},
        })
        gname = str(c.get("group") or "BODY")
        if gname not in group_to_idx:
            group_to_idx[gname] = len(collider_groups)
            collider_groups.append({"name": gname, "colliders": []})
        collider_groups[group_to_idx[gname]]["colliders"].append(c_idx)

    group_indices = list(range(len(collider_groups)))
    vrm_springs = [
        {
            "name": ch["name"],
            "joints": [
                {
                    "node_bone": bname,
                    "stiffness": round(max(0.05, stiff * (1.0 - 0.12 * idx)), 4),
                    "dragForce": round(drag, 4),
                    "gravityPower": round(grav, 4),
                    "gravityDir": [0.0, -1.0, 0.0],
                    "hitRadius": round(rad, 4),
                }
                for idx, bname in enumerate(ch["bones"])
            ],
            "colliderGroups": list(group_indices),
        }
        for ch in chains
    ]
    return {
        "schema": "angelo_secondary_spring_export_v2",
        "armature": str(armature_name),
        "layout": str(layout),
        "preset": str(spring_preset),
        "vrm_1_0": {
            "VRMC_springBone": {
                "specVersion": "1.0",
                "colliders": vrm_colliders,
                "colliderGroups": collider_groups,
                "springs": vrm_springs,
            },
        },
        "vrchat_physbone": {
            "version": "1.1",
            "pull": round(min(1.0, stiff * 0.25), 4),
            "spring": round(max(0.05, 1.0 - drag), 4),
            "gravity": round(grav, 4),
            "radius": round(rad, 4),
            "root_bones": [ch["bones"][0] for ch in chains if ch.get("bones")],
            "colliders": list(colliders),
        },
        "godot_spring_bone": {
            "node_type": "SpringBoneSimulator3D",
            "stiffness": round(stiff, 4),
            "drag": round(drag, 4),
            "gravity": round(grav, 4),
            "chains": [{"root": ch["bones"][0], "end": ch["bones"][-1]} for ch in chains if ch.get("bones")],
            "colliders": [
                {"bone": c.get("bone", ""), "shape": "CAPSULE", "radius": float(c.get("radius_m", 0.068))}
                for c in colliders
            ],
        },
        "unreal_kawaii_physics": {
            "damping": round(drag, 4),
            "stiffness": round(min(1.0, stiff * 0.45), 4),
            "radius_cm": round(rad * 100.0, 3),
            "root_bones": [ch["bones"][0] for ch in chains if ch.get("bones")],
            "capsule_limits": [
                {"bone": c.get("bone", ""), "radius_cm": round(float(c.get("radius_m", 0.068)) * 100.0, 2)}
                for c in colliders
            ],
        },
    }
