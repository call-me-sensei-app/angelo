# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, bounded parameter ranges & presets for Angelo's Coupled 6-Group Hair Guide Cage (NO_NUMPY_OK).

Clean-room GPL-2.0-or-later implementation defining 6 anatomical, layer-ordered hair groups
(Bangs, Sideburns, Side L1/L2, Back L1/L2), coupled mm/% macro adjustments with safe anatomical
bounds, per-group bounded overrides, visibility toggles, and non-destructive baseline-delta patching.
"""

import copy
import difflib
import math
import re

HAIR_GUIDE_CAGE_PROP = "angelo_hair_guide_cage_v1"
HAIR_GUIDE_GROUP_PROP = "angelo_hair_guide_group"
HAIR_GUIDE_ROLE_PROP = "angelo_hair_guide_role"
HAIR_GUIDE_OWNER_PROP = "angelo_hair_guide_owner"

GUIDE_CAGE_EMIT_MODES = ("BOTH", "MESH", "GUIDES_ONLY")
GUIDE_CAGE_PROFILES = ("CRESCENT", "DIAMOND", "FLAT_RIBBON", "OVAL")

# Six canonical layer-ordered anatomical groups (37 default guides total; strict DAG order).
GUIDE_CAGE_GROUP_ORDER = ("SIDEBURNS", "BACK_L1", "SIDE_L1", "BACK_L2", "SIDE_L2", "BANGS")

GUIDE_CAGE_GROUPS = {
    "BANGS": {
        "id": "BANGS", "label": "Bangs", "color_hex": "#F06A9B",
        "color_rgba": (0.94, 0.42, 0.61, 1.0), "default_count": 7,
        "overlap_rank": 6, "is_inner": False, "salon_zone": "bangs",
    },
    "SIDEBURNS": {
        "id": "SIDEBURNS", "label": "Sideburns", "color_hex": "#4A90E2",
        "color_rgba": (0.29, 0.56, 0.89, 1.0), "default_count": 4,
        "overlap_rank": 1, "is_inner": True, "salon_zone": "side_L",
    },
    "BACK_L1": {
        "id": "BACK_L1", "label": "Back Hair L1", "color_hex": "#C048B8",
        "color_rgba": (0.75, 0.28, 0.72, 1.0), "default_count": 7,
        "overlap_rank": 2, "is_inner": True, "salon_zone": "back",
    },
    "SIDE_L1": {
        "id": "SIDE_L1", "label": "Side Hair L1", "color_hex": "#F2994A",
        "color_rgba": (0.95, 0.60, 0.29, 1.0), "default_count": 6,
        "overlap_rank": 3, "is_inner": True, "salon_zone": "side_L",
    },
    "BACK_L2": {
        "id": "BACK_L2", "label": "Back Hair L2", "color_hex": "#8A6BE8",
        "color_rgba": (0.54, 0.42, 0.91, 1.0), "default_count": 7,
        "overlap_rank": 4, "is_inner": False, "salon_zone": "back",
    },
    "SIDE_L2": {
        "id": "SIDE_L2", "label": "Side Hair L2", "color_hex": "#2EB8A6",
        "color_rgba": (0.18, 0.72, 0.65, 1.0), "default_count": 6,
        "overlap_rank": 5, "is_inner": False, "salon_zone": "side_R",
    },
}

# Strictly bounded global coupled parameters: (min, max, default, unit).
GLOBAL_BOUNDS = {
    "part_x_mm": (-45.0, 45.0, 0.0, "mm"),
    "front_edge_mm": (-22.0, 22.0, 0.0, "mm"),
    "root_lift_pct": (45.0, 180.0, 100.0, "%"),
    "side_back_length_mm": (-110.0, 260.0, 0.0, "mm"),
    "layer_spacing_mm": (-4.0, 24.0, 0.0, "mm"),
    "bangs_length_mm": (-45.0, 55.0, 0.0, "mm"),
    "sideburn_length_mm": (-45.0, 110.0, 0.0, "mm"),
    "curl_inward_pct": (-100.0, 150.0, 35.0, "%"),
    "volume_pct": (65.0, 160.0, 100.0, "%"),
    "strand_width_scale": (0.55, 1.80, 1.0, "x"),
    "tip_taper_pct": (15.0, 100.0, 82.0, "%"),
}

# Strictly bounded per-group override parameters: (min, max, default, unit).
GROUP_BOUNDS = {
    "length_mm": (-90.0, 180.0, 0.0, "mm"),
    "spread_deg": (-25.0, 35.0, 0.0, "deg"),
    "lift_pct": (40.0, 180.0, 100.0, "%"),
    "radial_offset_mm": (-8.0, 25.0, 0.0, "mm"),
    "sweep_deg": (-45.0, 45.0, 0.0, "deg"),
    "curl_pct": (-120.0, 150.0, 0.0, "%"),
    "width_scale": (0.55, 1.75, 1.0, "x"),
}
GROUP_COUNT_BOUNDS = (2, 12)

GUIDE_CAGE_PRESETS = {
    "ANIME_BOB": {
        "title": "Anime Bob (Baseline)",
        "summary": "Canonical 37-guide chin-length anime bob with gentle off-center part, inward C-curl, and balanced 2-layer shells.",
        "globals": {
            "part_x_mm": -14.0, "front_edge_mm": 0.0, "root_lift_pct": 100.0,
            "side_back_length_mm": 0.0, "layer_spacing_mm": 0.0, "bangs_length_mm": 0.0,
            "sideburn_length_mm": 0.0, "curl_inward_pct": 38.0, "volume_pct": 100.0,
            "strand_width_scale": 1.0, "tip_taper_pct": 82.0,
        },
        "groups": {},
    },
    "SIDE_SWEPT_BOB": {
        "title": "Side-Swept Asymmetric Bob",
        "summary": "Deep left side-part with diagonally swept bangs, lifted crown arch, and light airy outer layer.",
        "globals": {
            "part_x_mm": -24.0, "front_edge_mm": 4.0, "root_lift_pct": 118.0,
            "side_back_length_mm": 12.0, "layer_spacing_mm": 2.5, "bangs_length_mm": 14.0,
            "sideburn_length_mm": 18.0, "curl_inward_pct": 28.0, "volume_pct": 106.0,
            "strand_width_scale": 0.96, "tip_taper_pct": 86.0,
        },
        "groups": {
            "BANGS": {"sweep_deg": 24.0, "lift_pct": 112.0},
            "SIDE_L2": {"curl_pct": -18.0, "length_mm": 10.0},
        },
    },
    "HIME_CUT": {
        "title": "Hime Cut",
        "summary": "Center-parted long straight back hair, crisp brow bangs, and blunt cheek-framing side locks.",
        "globals": {
            "part_x_mm": 0.0, "front_edge_mm": -2.0, "root_lift_pct": 92.0,
            "side_back_length_mm": 165.0, "layer_spacing_mm": 2.0, "bangs_length_mm": -4.0,
            "sideburn_length_mm": 38.0, "curl_inward_pct": 6.0, "volume_pct": 96.0,
            "strand_width_scale": 1.12, "tip_taper_pct": 42.0,
        },
        "groups": {
            "BANGS": {"spread_deg": 6.0, "width_scale": 1.15},
            "SIDE_L1": {"length_mm": -90.0, "curl_pct": -4.0},
            "SIDE_L2": {"length_mm": -80.0, "curl_pct": -4.0},
            "BACK_L1": {"length_mm": 30.0},
            "BACK_L2": {"length_mm": 20.0},
        },
    },
    "LONG_STRAIGHT": {
        "title": "Long Flowing Straight",
        "summary": "Sleek shoulder-to-chest straight anime hair with soft center-offset parting and airy outer sheen layer.",
        "globals": {
            "part_x_mm": 6.0, "front_edge_mm": 0.0, "root_lift_pct": 98.0,
            "side_back_length_mm": 190.0, "layer_spacing_mm": 3.5, "bangs_length_mm": 8.0,
            "sideburn_length_mm": 55.0, "curl_inward_pct": 12.0, "volume_pct": 102.0,
            "strand_width_scale": 1.04, "tip_taper_pct": 85.0,
        },
        "groups": {"BANGS": {"sweep_deg": -8.0}, "SIDE_L2": {"length_mm": -15.0}},
    },
    "SHORT_LAYERED": {
        "title": "Short Layered Shonen/Tomboy",
        "summary": "Compact lifted short cut with outward-flipped outer tips, light tapered nape, and parted fringe.",
        "globals": {
            "part_x_mm": -10.0, "front_edge_mm": -4.0, "root_lift_pct": 130.0,
            "side_back_length_mm": -62.0, "layer_spacing_mm": 4.0, "bangs_length_mm": -8.0,
            "sideburn_length_mm": -18.0, "curl_inward_pct": -32.0, "volume_pct": 112.0,
            "strand_width_scale": 0.88, "tip_taper_pct": 94.0,
        },
        "groups": {
            "BANGS": {"spread_deg": 10.0, "lift_pct": 120.0},
            "BACK_L2": {"curl_pct": -28.0, "length_mm": -16.0},
            "SIDE_L2": {"curl_pct": -24.0, "length_mm": -12.0},
        },
    },
    "WOLF_SHAG": {
        "title": "Layered Wolf Shag",
        "summary": "High-contrast two-tier wolf cut with voluminous short outer crown layer, flared inner nape, and wispy sideburns.",
        "globals": {
            "part_x_mm": -6.0, "front_edge_mm": 2.0, "root_lift_pct": 136.0,
            "side_back_length_mm": 78.0, "layer_spacing_mm": 6.5, "bangs_length_mm": 6.0,
            "sideburn_length_mm": 48.0, "curl_inward_pct": -22.0, "volume_pct": 116.0,
            "strand_width_scale": 0.90, "tip_taper_pct": 92.0,
        },
        "groups": {
            "SIDE_L2": {"length_mm": -52.0, "curl_pct": 20.0, "lift_pct": 122.0},
            "BACK_L2": {"length_mm": -58.0, "curl_pct": 18.0, "lift_pct": 126.0},
            "BACK_L1": {"length_mm": 32.0, "curl_pct": -42.0},
            "SIDE_L1": {"length_mm": 12.0, "curl_pct": -30.0},
        },
    },
}

GUIDE_CAGE_PRESET_NAMES = tuple(GUIDE_CAGE_PRESETS.keys())

_GROUP_ALIASES = {
    "FRONT": "BANGS", "FRINGE": "BANGS", "MAEGAMI": "BANGS", "前髪": "BANGS",
    "SIDEBURN": "SIDEBURNS", "MOMIAGE": "SIDEBURNS", "もみあげ": "SIDEBURNS",
    "SIDE1": "SIDE_L1", "SIDE_1": "SIDE_L1", "SIDE_LAYER_1": "SIDE_L1", "横髪1": "SIDE_L1",
    "SIDE2": "SIDE_L2", "SIDE_2": "SIDE_L2", "SIDE_LAYER_2": "SIDE_L2", "横髪2": "SIDE_L2",
    "BACK1": "BACK_L1", "BACK_1": "BACK_L1", "BACK_LAYER_1": "BACK_L1", "後ろ髪1": "BACK_L1",
    "BACK2": "BACK_L2", "BACK_2": "BACK_L2", "BACK_LAYER_2": "BACK_L2", "後ろ髪2": "BACK_L2",
}


def canonical_group_id(raw_gid):
    key = _GROUP_ALIASES.get(str(raw_gid or "").strip().upper().replace("-", "_").replace(" ", "_"), str(raw_gid or "").strip().upper().replace("-", "_").replace(" ", "_"))
    if key not in GUIDE_CAGE_GROUPS:
        raise ValueError(f"Unknown guide cage group {raw_gid!r} (allowed: {', '.join(GUIDE_CAGE_GROUP_ORDER)})")
    return key


def _nearest_hint(key, valid):
    hits = difflib.get_close_matches(str(key), [str(v) for v in valid], n=1, cutoff=0.45)
    return f" (did you mean '{hits[0]}'?)" if hits else ""


def _clamp_number(val, lo, hi, field_path, *, clamp_out_of_range, clamped_log):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{field_path}: expected number in [{lo}, {hi}], got {val!r}")
    try:
        fv = float(val)
    except OverflowError as exc:
        raise ValueError(f"{field_path}: number exceeds the supported range") from exc
    if not math.isfinite(fv):
        raise ValueError(f"{field_path}: non-finite number ({fv!r}) is not allowed")
    if fv < lo or fv > hi:
        if not clamp_out_of_range:
            raise ValueError(f"{field_path}: value {fv} outside safe bounds [{lo}, {hi}]")
        clamped = max(lo, min(hi, fv))
        clamped_log[field_path] = {"requested": round(fv, 4), "applied": round(clamped, 4), "bounds": [lo, hi]}
        return clamped
    return fv


def default_group_config(gid):
    cfg = {"visible": True, "count": int(GUIDE_CAGE_GROUPS[gid]["default_count"])}
    for k, (_lo, _hi, default, _unit) in GROUP_BOUNDS.items():
        cfg[k] = float(default)
    return cfg


def default_guide_cage_config(preset="ANIME_BOB"):
    """Return a clean canonical guide-cage config dict for ``preset`` (pure stdlib, NO_NUMPY_OK)."""
    key = str(preset or "ANIME_BOB").strip().upper()
    if key not in GUIDE_CAGE_PRESETS:
        raise KeyError(f"Unknown guide_cage_preset {preset!r} (available: {', '.join(GUIDE_CAGE_PRESET_NAMES)})")
    pdef = GUIDE_CAGE_PRESETS[key]
    globals_cfg = {k: float(default) for k, (_lo, _hi, default, _u) in GLOBAL_BOUNDS.items()}
    globals_cfg.update({k: float(v) for k, v in pdef["globals"].items()})
    groups_cfg = {gid: default_group_config(gid) for gid in GUIDE_CAGE_GROUP_ORDER}
    for gid, ov in (pdef.get("groups") or {}).items():
        groups_cfg[gid].update(ov)
    return {
        "schema": "angelo-hair-guide-cage/1", "preset": key, "auto_overlap_order": True, "show_roots": False,
        "overlay_baseline": False, "samples_v": 18, "profile": "CRESCENT", "globals": globals_cfg, "groups": groups_cfg,
    }


def extract_guide_cage_patch(params):
    """Normalize nested + top-level ``guide_cage`` fields identically for PREVIEW and execution (NO_NUMPY_OK)."""
    raw_gc = params.get("guide_cage")
    if raw_gc is not None and not isinstance(raw_gc, dict):
        raise ValueError(f"guide_cage must be a dict, got {type(raw_gc).__name__}")
    patch = copy.deepcopy(raw_gc) if isinstance(raw_gc, dict) else {}
    if params.get("guide_cage_preset") and not patch.get("preset"):
        patch["preset"] = params["guide_cage_preset"]
    for key in ("auto_overlap_order", "show_roots", "overlay_baseline", "group_visibility", "reset_to_baseline"):
        if key in params and params[key] is not None:
            patch[key] = copy.deepcopy(params[key])
    return patch


_CAGE_TOP_KEYS = frozenset({
    "schema", "preset", "baseline_preset", "auto_overlap_order", "show_roots",
    "overlay_baseline", "samples_v", "profile", "globals", "groups",
    "group_visibility", "reset_to_baseline", *GLOBAL_BOUNDS.keys(),
})


def validate_guide_cage_config(raw_cfg=None, *, preset=None, clamp_out_of_range=True):
    """Validate, normalize, and bound-clamp a coupled hair guide-cage config (NO_NUMPY_OK).

    Returns ``(normalized_config, clamped_params_dict)``.
    """
    if raw_cfg is not None and not isinstance(raw_cfg, dict):
        raise ValueError(f"guide_cage must be a dict, got {type(raw_cfg).__name__}")
    raw = copy.deepcopy(raw_cfg) if isinstance(raw_cfg, dict) else {}
    for rk in raw:
        if rk not in _CAGE_TOP_KEYS:
            raise ValueError(f"guide_cage.{rk}: unknown parameter{_nearest_hint(rk, _CAGE_TOP_KEYS)}")
    chosen_preset = str(preset or raw.get("preset") or "ANIME_BOB").strip().upper()
    base = default_guide_cage_config(chosen_preset)
    base["baseline_preset"] = str(raw.get("baseline_preset") or "ANIME_BOB").strip().upper()
    if base["baseline_preset"] not in GUIDE_CAGE_PRESETS:
        raise ValueError(f"Unknown baseline_preset {base['baseline_preset']!r}")
    clamped = {}

    for bkey in ("auto_overlap_order", "show_roots", "overlay_baseline"):
        if bkey in raw and raw[bkey] is not None:
            base[bkey] = bool(raw[bkey])
    if "samples_v" in raw and raw["samples_v"] is not None:
        base["samples_v"] = int(round(_clamp_number(raw["samples_v"], 10.0, 36.0, "samples_v", clamp_out_of_range=clamp_out_of_range, clamped_log=clamped)))
    if "profile" in raw and raw["profile"] is not None:
        prof = str(raw["profile"]).strip().upper()
        if prof not in GUIDE_CAGE_PROFILES:
            raise ValueError(f"Unsupported profile {prof!r} (allowed: {', '.join(GUIDE_CAGE_PROFILES)})")
        base["profile"] = prof

    nested_globals = raw.get("globals")
    if nested_globals is not None and not isinstance(nested_globals, dict):
        raise ValueError("guide_cage.globals must be a dict")
    raw_globals = dict(nested_globals) if isinstance(nested_globals, dict) else {}
    for k in GLOBAL_BOUNDS:
        if k in raw and raw[k] is not None:
            if k in raw_globals and raw_globals[k] is not None and float(raw_globals[k]) != float(raw[k]):
                raise ValueError(f"Conflicting values for {k!r} in guide_cage.{k} and guide_cage.globals.{k}")
            raw_globals[k] = raw[k]
    for k, v in raw_globals.items():
        if k not in GLOBAL_BOUNDS:
            raise ValueError(f"Unknown guide cage global parameter {k!r}{_nearest_hint(k, GLOBAL_BOUNDS)}")
        lo, hi, _df, _u = GLOBAL_BOUNDS[k]
        base["globals"][k] = _clamp_number(v, lo, hi, f"globals.{k}", clamp_out_of_range=clamp_out_of_range, clamped_log=clamped)

    raw_groups = raw.get("groups")
    if raw_groups is not None:
        if not isinstance(raw_groups, dict):
            raise ValueError("guide_cage.groups must be a dict keyed by group ID")
        for raw_gid, g_ov in raw_groups.items():
            gid = canonical_group_id(raw_gid)
            if not isinstance(g_ov, dict):
                raise ValueError(f"groups.{gid} must be a dict")
            dst = base["groups"][gid]
            for gk, gv in g_ov.items():
                if gv is None:
                    continue
                if gk == "visible":
                    dst["visible"] = bool(gv)
                elif gk == "count":
                    c_lo, c_hi = GROUP_COUNT_BOUNDS
                    dst["count"] = int(round(_clamp_number(gv, float(c_lo), float(c_hi), f"groups.{gid}.count", clamp_out_of_range=clamp_out_of_range, clamped_log=clamped)))
                elif gk in GROUP_BOUNDS:
                    lo, hi, _df, _u = GROUP_BOUNDS[gk]
                    dst[gk] = _clamp_number(gv, lo, hi, f"groups.{gid}.{gk}", clamp_out_of_range=clamp_out_of_range, clamped_log=clamped)
                else:
                    raise ValueError(f"groups.{gid}.{gk}: unknown parameter{_nearest_hint(gk, ('visible', 'count', *GROUP_BOUNDS))}")

    if isinstance(raw.get("group_visibility"), dict):
        for raw_gid, vis in raw["group_visibility"].items():
            base["groups"][canonical_group_id(raw_gid)]["visible"] = bool(vis)

    return base, clamped


def patch_guide_cage_config(current_cfg, patch_dict, *, clamp_out_of_range=True):
    """Apply a non-destructive partial patch onto an existing guide-cage config (NO_NUMPY_OK)."""
    cur, _ = validate_guide_cage_config(current_cfg, clamp_out_of_range=True)
    if not isinstance(patch_dict, dict):
        raise ValueError("Guide cage patch must be a dict")
    for pk in patch_dict:
        if pk not in _CAGE_TOP_KEYS:
            raise ValueError(f"guide_cage.{pk}: unknown parameter{_nearest_hint(pk, _CAGE_TOP_KEYS)}")

    if patch_dict.get("reset_to_baseline"):
        bp = str(patch_dict.get("baseline_preset") or cur.get("baseline_preset") or "ANIME_BOB").strip().upper()
        target_preset = str(patch_dict.get("preset") or bp).strip().upper()
        cur = default_guide_cage_config(target_preset)
        cur["baseline_preset"] = bp
    elif patch_dict.get("preset"):
        prev_bp = str(cur.get("baseline_preset") or "ANIME_BOB").strip().upper()
        cur = default_guide_cage_config(patch_dict["preset"])
        cur["baseline_preset"] = str(patch_dict.get("baseline_preset") or prev_bp).strip().upper()

    merged = copy.deepcopy(cur)
    for flag in ("auto_overlap_order", "show_roots", "overlay_baseline", "samples_v", "profile", "baseline_preset"):
        if flag in patch_dict and patch_dict[flag] is not None:
            merged[flag] = patch_dict[flag]
    p_globals = patch_dict.get("globals")
    if p_globals is not None and not isinstance(p_globals, dict):
        raise ValueError("guide_cage.globals must be a dict")
    if isinstance(p_globals, dict):
        for k, v in p_globals.items():
            if k not in GLOBAL_BOUNDS:
                raise ValueError(f"Unknown guide cage global parameter {k!r}{_nearest_hint(k, GLOBAL_BOUNDS)}")
            merged["globals"][k] = v
    for k in GLOBAL_BOUNDS:
        if k in patch_dict and patch_dict[k] is not None:
            if isinstance(p_globals, dict) and k in p_globals and p_globals[k] is not None and float(p_globals[k]) != float(patch_dict[k]):
                raise ValueError(f"Conflicting values for {k!r} in guide_cage.{k} and guide_cage.globals.{k}")
            merged["globals"][k] = patch_dict[k]
    if isinstance(patch_dict.get("groups"), dict):
        for raw_gid, g_ov in patch_dict["groups"].items():
            gid = canonical_group_id(raw_gid)
            if isinstance(g_ov, dict):
                merged["groups"][gid].update(g_ov)
    if isinstance(patch_dict.get("group_visibility"), dict):
        for raw_gid, vis in patch_dict["group_visibility"].items():
            merged["groups"][canonical_group_id(raw_gid)]["visible"] = bool(vis)
    return validate_guide_cage_config(merged, clamp_out_of_range=clamp_out_of_range)


def list_guide_cage_presets():
    return [
        {"id": k, "title": p["title"], "summary": p["summary"], "part_x_mm": p["globals"]["part_x_mm"],
         "side_back_length_mm": p["globals"]["side_back_length_mm"], "layer_spacing_mm": p["globals"]["layer_spacing_mm"]}
        for k, p in GUIDE_CAGE_PRESETS.items()
    ]


def guide_cage_bounds_summary():
    """Return machine-readable bounds and group metadata for AI-agent introspection."""
    return {
        "globals": {k: {"min": lo, "max": hi, "default": df, "unit": unit} for k, (lo, hi, df, unit) in GLOBAL_BOUNDS.items()},
        "group_overrides": {
            "visible": {"type": "boolean", "default": True},
            "count": {"min": GROUP_COUNT_BOUNDS[0], "max": GROUP_COUNT_BOUNDS[1], "unit": "strands"},
            **{k: {"min": lo, "max": hi, "default": df, "unit": unit} for k, (lo, hi, df, unit) in GROUP_BOUNDS.items()},
        },
        "groups": [
            {"id": gid, "label": GUIDE_CAGE_GROUPS[gid]["label"], "color_hex": GUIDE_CAGE_GROUPS[gid]["color_hex"],
             "default_count": GUIDE_CAGE_GROUPS[gid]["default_count"], "overlap_rank": GUIDE_CAGE_GROUPS[gid]["overlap_rank"],
             "is_inner": GUIDE_CAGE_GROUPS[gid]["is_inner"]}
            for gid in GUIDE_CAGE_GROUP_ORDER
        ],
    }


GUIDE_CAGE_CATALOG_ALIASES = {
    "guide_cage": ["hair_salon_ops", "stylized_hair_spec"], "hair_guide_cage": ["hair_salon_ops", "stylized_hair_spec"],
    "coupled_hair_guides": ["hair_salon_ops", "stylized_hair_spec"], "procedural_hairstyle": ["hair_salon_ops", "stylized_hair_spec"],
    "overlap_order": ["hair_salon_ops", "stylized_hair_spec"], "crown_part": ["hair_salon_ops", "stylized_hair_spec"],
    "layer_spacing_mm": ["hair_salon_ops"], "front_edge_mm": ["hair_salon_ops"], "part_x_mm": ["hair_salon_ops"],
    "anime_bob": ["hair_salon_ops", "anime_hair_style"], "hime_cut": ["hair_salon_ops", "anime_hair_style"], "wolf_shag": ["hair_salon_ops", "anime_hair_style"],
    "前髪": ["hair_salon_ops", "stylized_hair_spec"], "横髪": ["hair_salon_ops", "stylized_hair_spec"], "後ろ髪": ["hair_salon_ops", "stylized_hair_spec"],
    "もみあげ": ["hair_salon_ops", "stylized_hair_spec"], "分け目": ["hair_salon_ops", "stylized_hair_spec"], "重なり順": ["hair_salon_ops", "stylized_hair_spec"],
    "プロシージャル髪": ["hair_salon_ops", "stylized_hair_spec"], "发缝": ["hair_salon_ops", "stylized_hair_spec"], "가르마": ["hair_salon_ops", "stylized_hair_spec"],
}


def staged_live_name(context, ref, obj):
    """Resolve final committed live name across renames, ``name_claims``, and private staged clones (NO_NUMPY_OK)."""
    from ... import program_names as _pnames
    if obj is None:
        return str(ref or "")
    if isinstance(obj, str):
        return obj
    extras = getattr(context, "extras", None) or {}
    if not ref:
        ref = next((h for h, o in (getattr(context, "objects", None) or {}).items() if o is obj), None)
    if ref and ref in (extras.get("renames") or {}):
        return str(extras["renames"][ref])
    claims = extras.get(_pnames.CLAIMS) or extras.get("claims") or {}
    if getattr(obj, "name", None) in claims:
        return str(claims[obj.name])
    nm = _pnames.current_name(extras, ref, obj) if ref else (_pnames.committed_name(extras, obj) or obj.name)
    if not nm or nm == obj.name:
        orig = (getattr(context, "originals", None) or {}).get(ref) if ref else None
        if orig is not None and getattr(orig, "name", None):
            nm = orig.name
    return re.sub(r"^__angelo_copy_[0-9a-fA-F]+_", "", str(nm or obj.name))


def resolve_logical_ref_name(context, ref, obj=None):
    """Resolve an object reference or ``$alias`` to its committed logical name."""
    if obj is not None:
        return staged_live_name(context, ref, obj)
    raw = str(ref or "").strip()
    if not raw:
        return ""
    aliases_map = getattr(context, "aliases", None) or {}
    for cand in (raw, f"${raw.lstrip('$')}", raw.lstrip("$")):
        if cand in aliases_map:
            return staged_live_name(context, cand, aliases_map[cand])
    planned = (getattr(context, "extras", None) or {}).get("v400_planned_aliases") or {}
    if raw.startswith("$") and raw.lstrip("$") in planned:
        return str(planned[raw.lstrip("$")])
    return raw


def find_existing_by_live_name(context, nm):
    """Look up an object by final committed logical name across ``context.objects``, ``live_scene``, and ``scene``."""
    live_sc = getattr(context, "live_scene", None) or getattr(context, "scene", None)
    renames = (getattr(context, "extras", None) or {}).get("renames") or {}
    renamed_origs = [orig for h, orig in (getattr(context, "originals", None) or {}).items() if h in renames and renames[h] != getattr(orig, "name", None)]
    for h, o in (getattr(context, "objects", None) or {}).items():
        if staged_live_name(context, h, o) == nm:
            return o
    if live_sc is not None and hasattr(live_sc, "objects"):
        hit = live_sc.objects.get(nm)
        if hit is not None and not any(hit == r for r in renamed_origs):
            return hit
        objs = live_sc.objects.values() if isinstance(live_sc.objects, dict) else live_sc.objects
        for o in objs:
            if not any(o == r for r in renamed_origs) and staged_live_name(context, None, o) == nm:
                return o
    return None


def pending_rename_conflict(context, nm):
    """Return True if ``nm`` is reserved as a target or unreleased live source of a pending rename in this program."""
    extras = getattr(context, "extras", None) or {}
    renames = extras.get("renames") or {}
    if not renames or not nm:
        return False
    if nm in renames.values():
        return True
    origs, live_nms = (getattr(context, "originals", None) or {}), (extras.get("live_names") or {})
    return any(h in renames and (getattr(origs.get(h), "name", None) == nm or live_nms.get(h) == nm) for h in renames)
