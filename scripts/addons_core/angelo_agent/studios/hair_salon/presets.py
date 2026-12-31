# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Seven curated starter salon recipes all compiled from one shared straight base hair spec (NO_NUMPY_OK)."""

import copy

from .spec import DEFAULT_ANCHORS, DEFAULT_BASE_HAIR

SALON_PRESETS = {
    "BRAIDED_PONYTAIL": {
        "title": "Braided Ponytail",
        "summary": "High gathered ponytail transitioning into a relaxed 3-strand hanging braid with face-framing bangs.",
        "base_hair": dict(DEFAULT_BASE_HAIR, length_hu=1.55, density=26),
        "anchors": copy.deepcopy(DEFAULT_ANCHORS),
        "steps": [
            {"step_id": "part_front", "kind": "partition", "zone": "bangs", "group": "group:bangs"},
            {"step_id": "cut_bangs", "kind": "cut", "zone": "group:bangs", "length_hu": 0.42, "taper": 0.78},
            {"step_id": "tie_main", "kind": "tie", "zone": "back", "anchor": "high_pony", "group": "group:pony"},
            {"step_id": "braid_pony", "kind": "braid", "zone": "group:pony", "anchor": "high_pony",
             "style": "HANGING", "weave": "OVERHAND", "looseness": 0.35, "fineness": 0.55, "braid_length": 0.82},
            {"step_id": "loosen_crown", "kind": "loosen", "zone": "crown", "amount": 0.25},
            {"step_id": "tie_band", "kind": "ornament", "anchor": "high_pony", "ornament_kind": "RIBBON_TIE", "color_rgb": [0.78, 0.14, 0.22]},
        ],
    },
    "TWIN_BRAIDS": {
        "title": "Twin Braids",
        "summary": "Symmetric left/right split twin hanging braids with soft face-framing side locks.",
        "base_hair": dict(DEFAULT_BASE_HAIR, length_hu=1.45, density=28),
        "anchors": copy.deepcopy(DEFAULT_ANCHORS),
        "steps": [
            {"step_id": "part_L", "kind": "partition", "zone": "left", "group": "group:left_tail"},
            {"step_id": "part_R", "kind": "partition", "zone": "right", "group": "group:right_tail"},
            {"step_id": "cut_bangs", "kind": "cut", "zone": "bangs", "length_hu": 0.38, "taper": 0.82},
            {"step_id": "tie_L", "kind": "tie", "zone": "group:left_tail", "anchor": "twin_L"},
            {"step_id": "tie_R", "kind": "tie", "zone": "group:right_tail", "anchor": "twin_R"},
            {"step_id": "braid_L", "kind": "braid", "zone": "group:left_tail", "anchor": "twin_L",
             "style": "HANGING", "weave": "OVERHAND", "looseness": 0.30, "fineness": 0.60, "braid_length": 0.85},
            {"step_id": "braid_R", "kind": "braid", "zone": "group:right_tail", "anchor": "twin_R",
             "style": "HANGING", "weave": "OVERHAND", "looseness": 0.30, "fineness": 0.60, "braid_length": 0.85},
            {"step_id": "ribbon_L", "kind": "ornament", "anchor": "twin_L", "ornament_kind": "HAIR_TIE"},
            {"step_id": "ribbon_R", "kind": "ornament", "anchor": "twin_R", "ornament_kind": "HAIR_TIE"},
        ],
    },
    "HALF_UP_BUN": {
        "title": "Half-Up Braided Bun",
        "summary": "Upper crown gathered into a voluminous wrapped bun with extensions while lower hair flows loose.",
        "base_hair": dict(DEFAULT_BASE_HAIR, length_hu=1.50, density=28),
        "anchors": copy.deepcopy(DEFAULT_ANCHORS),
        "steps": [
            {"step_id": "part_upper", "kind": "partition", "zone": "top", "group": "group:upper"},
            {"step_id": "cut_bangs", "kind": "cut", "zone": "bangs", "length_hu": 0.40, "taper": 0.80},
            {"step_id": "tie_upper", "kind": "tie", "zone": "group:upper", "anchor": "half_up"},
            {"step_id": "bun_upper", "kind": "bun", "zone": "group:upper", "anchor": "half_up",
             "turns": 2.6, "radius_hu": 0.14, "ellipticity": 0.88, "extensions": 6},
            {"step_id": "loosen_bun", "kind": "loosen", "zone": "group:upper", "amount": 0.22},
            {"step_id": "pin_orn", "kind": "ornament", "anchor": "half_up", "ornament_kind": "HAIRPIN", "color_rgb": [0.88, 0.72, 0.28]},
        ],
    },
    "TWIN_BUNS": {
        "title": "Twin Odango Buns",
        "summary": "High twin wrapped buns with anchor-level extensions and loose bangs/side locks.",
        "base_hair": dict(DEFAULT_BASE_HAIR, length_hu=1.25, density=26),
        "anchors": {
            **copy.deepcopy(DEFAULT_ANCHORS),
            "odango_L": {"az": 248.0, "el": 52.0, "offset_hu": 0.055, "radius_hu": 0.060},
            "odango_R": {"az": 112.0, "el": 52.0, "offset_hu": 0.055, "radius_hu": 0.060},
        },
        "steps": [
            {"step_id": "cut_bangs", "kind": "cut", "zone": "bangs", "length_hu": 0.36, "taper": 0.85},
            {"step_id": "part_L", "kind": "partition", "zone": "left", "group": "group:bun_L"},
            {"step_id": "part_R", "kind": "partition", "zone": "right", "group": "group:bun_R"},
            {"step_id": "tie_L", "kind": "tie", "zone": "group:bun_L", "anchor": "odango_L"},
            {"step_id": "tie_R", "kind": "tie", "zone": "group:bun_R", "anchor": "odango_R"},
            {"step_id": "bun_L", "kind": "bun", "zone": "group:bun_L", "anchor": "odango_L", "turns": 2.4, "radius_hu": 0.13, "extensions": 5},
            {"step_id": "bun_R", "kind": "bun", "zone": "group:bun_R", "anchor": "odango_R", "turns": 2.4, "radius_hu": 0.13, "extensions": 5},
            {"step_id": "orn_L", "kind": "ornament", "anchor": "odango_L", "ornament_kind": "RIBBON_TIE"},
            {"step_id": "orn_R", "kind": "ornament", "anchor": "odango_R", "ornament_kind": "RIBBON_TIE"},
        ],
    },
    "CROWN_FRENCH_BRAID": {
        "title": "Crown French Braid",
        "summary": "Scalp-hugging French geodesic braid sweeping across the crown with progressive feeder locks.",
        "base_hair": dict(DEFAULT_BASE_HAIR, length_hu=1.35, density=26),
        "anchors": copy.deepcopy(DEFAULT_ANCHORS),
        "steps": [
            {"step_id": "cut_bangs", "kind": "cut", "zone": "bangs", "length_hu": 0.44, "taper": 0.75},
            {"step_id": "french_crown", "kind": "braid", "zone": "crown", "anchor": "low_pony",
             "style": "FRENCH", "weave": "OVERHAND", "looseness": 0.32, "fineness": 0.62, "braid_length": 0.90,
             "path_az_el": [[280.0, 28.0], [235.0, 42.0], [180.0, 38.0], [125.0, 42.0], [80.0, 28.0]]},
            {"step_id": "loosen_braid", "kind": "loosen", "zone": "crown", "amount": 0.28},
        ],
    },
    "TOPSY_TAIL_HALF_UP": {
        "title": "Topsy-Tail Half-Up",
        "summary": "Half-up tie inverted through a split crown aperture (kururinpa) with counter-twisted banks.",
        "base_hair": dict(DEFAULT_BASE_HAIR, length_hu=1.45, density=26),
        "anchors": copy.deepcopy(DEFAULT_ANCHORS),
        "steps": [
            {"step_id": "part_top", "kind": "partition", "zone": "top", "group": "group:half"},
            {"step_id": "cut_bangs", "kind": "cut", "zone": "bangs", "length_hu": 0.42, "taper": 0.80},
            {"step_id": "tie_half", "kind": "tie", "zone": "group:half", "anchor": "half_up"},
            {"step_id": "kururinpa", "kind": "topsy_tail", "zone": "group:half", "anchor": "half_up", "twist_deg": 175.0, "aperture_hu": 0.085},
            {"step_id": "loosen_banks", "kind": "loosen", "zone": "group:half", "amount": 0.25},
            {"step_id": "bow_orn", "kind": "ornament", "anchor": "half_up", "ornament_kind": "RIBBON_TIE", "color_rgb": [0.22, 0.36, 0.72]},
        ],
    },
    "TRADITIONAL_UPDO": {
        "title": "Traditional Chignon Updo",
        "summary": "All-up classical coiled chignon with sculpted bangs, side pillows, volume extensions, and kanzashi pin.",
        "base_hair": dict(DEFAULT_BASE_HAIR, length_hu=1.50, density=30),
        "anchors": copy.deepcopy(DEFAULT_ANCHORS),
        "steps": [
            {"step_id": "part_bangs", "kind": "partition", "zone": "bangs", "group": "group:bangs"},
            {"step_id": "cut_bangs", "kind": "cut", "zone": "group:bangs", "length_hu": 0.38, "taper": 0.78},
            {"step_id": "tie_all", "kind": "tie", "zone": "back", "anchor": "crown_top", "group": "group:updo"},
            {"step_id": "coil_chignon", "kind": "coil", "zone": "group:updo", "anchor": "crown_top",
             "turns": 3.0, "radius_hu": 0.17, "ellipticity": 0.76, "extensions": 8},
            {"step_id": "loosen_sides", "kind": "loosen", "zone": "side_L", "amount": 0.22},
            {"step_id": "loosen_sides_r", "kind": "loosen", "zone": "side_R", "amount": 0.22},
            {"step_id": "kanzashi", "kind": "ornament", "anchor": "crown_top", "ornament_kind": "KANZASHI", "color_rgb": [0.84, 0.16, 0.18]},
        ],
    },
}


def get_salon_preset(name):
    key = str(name or "").strip().upper()
    if key not in SALON_PRESETS:
        raise KeyError(f"Unknown salon preset {name!r} (available: {', '.join(sorted(SALON_PRESETS))})")
    raw = copy.deepcopy(SALON_PRESETS[key])
    raw["preset"] = key
    return raw


def list_salon_presets():
    return [
        {
            "id": k,
            "title": v["title"],
            "summary": v["summary"],
            "step_count": len(v["steps"]),
            "step_kinds": [s["kind"] for s in v["steps"]],
        }
        for k, v in SALON_PRESETS.items()
    ]
