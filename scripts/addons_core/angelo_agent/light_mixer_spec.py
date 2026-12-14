# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, pure linear multi-pass Light Mixer math, and Gobo/IES presets (no bpy, no numpy)."""

import json
import math
import re

from .action_schema_types import array, boolean, enum, nullable, number, obj, text

LIGHT_MIXER_PROP = "angelo_light_mixer_v1"
GOBO_PROP = "angelo_gobo_pattern"

MIXER_OPERATIONS = ("SETUP_GROUPS", "LIST", "SET_CHANNEL", "SOLO", "MUTE", "RESET", "PUSH_TO_SCENE")
LIGHT_MIXER_OPS = MIXER_OPERATIONS

TINT_PRESET_RGB = {
    "NEUTRAL": (1.0, 1.0, 1.0, 1.0),
    "WARM": (1.0, 0.86, 0.72, 1.0),
    "COOL": (0.76, 0.88, 1.0, 1.0),
    "CUSTOM": (0.94, 0.78, 0.96, 1.0),
}

GOBO_PATTERNS = (
    "NONE",
    "WINDOW_BLINDS",
    "LEAF_CANOPY",
    "WINDOW_GRID",
    "ARCH_WINDOW",
    "STRIP_SOFTBOX",
    "SPOT_FRESNEL",
    "CAUSTIC_RIPPLE",
    "WALL_WASH_IES",
)

_SAFE_GROUP = re.compile(r"[^A-Za-z0-9_]+")


def sanitize_group_label(raw_name):
    """Build a deterministic safe Light Group identifier."""
    slug = _SAFE_GROUP.sub("_", str(raw_name or "").strip()).strip("_")[:48]
    if not slug:
        slug = "Light"
    return slug if slug.startswith("LG_") else f"LG_{slug}"


def ev_multiplier(ev):
    """Convert exposure stops (EV) to a clamped positive linear gain."""
    clamped = max(-12.0, min(12.0, float(ev)))
    return math.pow(2.0, clamped)


def default_channel(group_label, baseline_energy=100.0, baseline_color=(1.0, 1.0, 1.0), is_world=False):
    return {
        "group": str(group_label),
        "ev": 0.0,
        "tint": [1.0, 1.0, 1.0, 1.0],
        "muted": False,
        "solo": False,
        "is_world": bool(is_world),
        "baseline_energy": float(baseline_energy),
        "baseline_color": [float(baseline_color[i]) for i in range(3)],
    }


def default_mixer_store():
    return {"version": 1, "channels": {}, "order": [], "light_baselines": {}, "initial_baselines": {}}


def parse_mixer_store(raw):
    if isinstance(raw, dict):
        data = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return default_mixer_store()
    else:
        return default_mixer_store()
    if not isinstance(data, dict):
        return default_mixer_store()
    channels = {
        str(k): dict(v) for k, v in (data.get("channels") or {}).items()
        if isinstance(v, dict)
    }
    order = [k for k in (data.get("order") or []) if k in channels]
    for k in channels:
        if k not in order:
            order.append(k)
    baselines = {
        str(k): dict(v) for k, v in (data.get("light_baselines") or {}).items()
        if isinstance(v, dict)
    }
    raw_initial = data.get("initial_baselines")
    if isinstance(raw_initial, dict) and raw_initial:
        initial = {str(k): dict(v) for k, v in raw_initial.items() if isinstance(v, dict)}
    else:
        initial = {k: dict(v) for k, v in baselines.items()}
    return {
        "version": 1,
        "channels": channels,
        "order": order,
        "light_baselines": baselines,
        "initial_baselines": initial,
    }


def serialize_mixer_store(store):
    return json.dumps(parse_mixer_store(store), sort_keys=True, separators=(",", ":"))


def effective_channel_gains(channels):
    """Compute effective per-group RGB linear multipliers honoring solo & mute rules."""
    any_solo = any(bool(ch.get("solo", False)) for ch in channels.values())
    gains = {}
    for gname, ch in channels.items():
        active = (not bool(ch.get("muted", False))) and (not any_solo or bool(ch.get("solo", False)))
        if not active:
            gains[gname] = (0.0, 0.0, 0.0)
            continue
        mult = ev_multiplier(ch.get("ev", 0.0))
        tint = ch.get("tint") or (1.0, 1.0, 1.0, 1.0)
        gains[gname] = (mult * float(tint[0]), mult * float(tint[1]), mult * float(tint[2]))
    return gains


def combine_light_group_passes(passes, channels):
    """Pure-Python linear multi-pass Light Group compositor: sum_g (pass_g * 2^ev_g * tint_g)."""
    gains = effective_channel_gains(channels)
    if not passes:
        return []
    first = next(iter(passes.values()))
    n_pix = len(first)
    out = [[0.0, 0.0, 0.0] for _ in range(n_pix)]
    for gname, pixels in passes.items():
        gr, gg, gb = gains.get(gname, (1.0, 1.0, 1.0))
        if gr == 0.0 and gg == 0.0 and gb == 0.0:
            continue
        for idx in range(min(n_pix, len(pixels))):
            pr, pg, pb = pixels[idx][0], pixels[idx][1], pixels[idx][2]
            out[idx][0] += pr * gr
            out[idx][1] += pg * gg
            out[idx][2] += pb * gb
    return [tuple(p) for p in out]


def tint_rgb_to_temp_k(tint):
    """Estimate approximate correlated color temperature (Kelvin) from a linear RGBA tint."""
    if not tint or len(tint) < 3:
        return 6500
    r, b = max(0.01, float(tint[0])), max(0.01, float(tint[2]))
    ratio = b / r
    temp = 6500.0 * (ratio ** 1.15)
    return int(round(max(1800.0, min(15000.0, temp)) / 50.0) * 50)


def compute_pushed_light_params(base_energy, base_color, ev, tint, active):
    """Compute exact live Blender light energy & RGB color for Push to Scene Lights."""
    if not active:
        return 0.0, (float(base_color[0]), float(base_color[1]), float(base_color[2]))
    gain = ev_multiplier(ev)
    energy = max(0.0, float(base_energy) * gain)
    tr, tg, tb = float(tint[0]), float(tint[1]), float(tint[2])
    color = (
        max(0.0, min(1.0, float(base_color[0]) * tr)),
        max(0.0, min(1.0, float(base_color[1]) * tg)),
        max(0.0, min(1.0, float(base_color[2]) * tb)),
    )
    return energy, color


LIGHT_MIXER_ADJUST_SCHEMA = obj({
    "operation": enum(MIXER_OPERATIONS, "SETUP_GROUPS"),
    "group_name": nullable(text(63)),
    "ev": nullable(number(-10.0, 10.0)),
    "tint": nullable(array(number(0.0, 1.0), 4, 4)),
    "muted": nullable({"type": "boolean"}),
    "solo": nullable({"type": "boolean"}),
    "assign_all_lights": boolean(True),
}, ["operation"])

LIGHT_GOBO_IES_SCHEMA = obj({
    "pattern": enum(GOBO_PATTERNS, "WINDOW_BLINDS"),
    "scale": number(0.1, 20.0, 2.0),
    "contrast": number(0.0, 1.0, 0.75),
    "rotation_deg": number(-360.0, 360.0, 0.0),
    "softness": number(0.0, 1.0, 0.2),
    "ies_falloff": number(0.5, 8.0, 2.2),
    "enable": boolean(True),
}, ["pattern"])

LIGHT_MIXER_SCHEMAS = {
    "light_mixer_adjust": LIGHT_MIXER_ADJUST_SCHEMA,
    "light_gobo_ies": LIGHT_GOBO_IES_SCHEMA,
}
LIGHT_MIXER_SCENE_KINDS = frozenset({"light_mixer_adjust"})
LIGHT_MIXER_MUTATIONS = {
    "light_mixer_adjust": ("scene",),
    "light_gobo_ies": ("object", "light"),
}
LIGHT_MIXER_CREATES = {}
LIGHT_MIXER_NOTES = {
    "light_mixer_adjust": (
        "light_mixer_adjust: targets the bound scene handle (auto-bound when omitted) to configure Cycles Light Groups, "
        "adjust per-light EV exposure/RGBA tint/solo/mute live in the post-render Light Mixer, reset to baseline, or "
        "Push to Scene Lights (baking mixer EV & tint directly back onto scene lights & World)."
    ),
    "light_gobo_ies": (
        "light_gobo_ies: targets a LIGHT object to install or clear one of 8 procedural shader-node Gobo / IES "
        "projection patterns (WINDOW_BLINDS, LEAF_CANOPY, WINDOW_GRID, ARCH_WINDOW, STRIP_SOFTBOX, SPOT_FRESNEL, "
        "CAUSTIC_RIPPLE, WALL_WASH_IES, or NONE) with scale, contrast, rotation, softness, and IES cosine falloff."
    ),
}


def canonical_light_mixer_adjust(result, _raw):
    params = result["parameters"]
    op_mode = params["operation"]
    if op_mode in ("SET_CHANNEL", "SOLO", "MUTE") and not params.get("group_name"):
        raise ValueError(f"light_mixer_adjust operation {op_mode} requires a non-empty group_name")


def light_mixer_spec_rules():
    return {"light_mixer_adjust": canonical_light_mixer_adjust}


def light_mixer_references(_operation):
    return []


def light_mixer_work_counts(_kind, _params, base_counts):
    return base_counts
