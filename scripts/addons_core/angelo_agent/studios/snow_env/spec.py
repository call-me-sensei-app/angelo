# SPDX-FileCopyrightText: 2026 David Xu (dxu/wobble-fx, MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema, 12-layer toggle manifest & presets for ``snow_env_ops`` (NO_NUMPY_OK)."""

from __future__ import annotations

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

SNOW_ENV_OPS = (
    "SETUP",
    "STAMP_TRACKS",
    "STEP_REFILL",
    "SNOW_CAP",
    "TOGGLE_LAYERS",
    "INSPECT",
)

SNOW_LAYER_NAMES = (
    "skylight",
    "snowdrifts",
    "accumulation",
    "deformation",
    "subsurface",
    "crystal_grains",
    "glints",
    "powder",
    "snowfall",
    "spindrift",
    "refill",
    "ice_halo",
)

SNOW_ENV_PRESETS = (
    "ALPINE_POWDER",
    "ARCTIC_ICE_HALO",
    "BLIZZARD_WHITEOUT",
    "SKI_CORDUROY",
    "THAWING_SLUSH",
)

SNOW_STAMP_KINDS = ("SPHERE", "WHEEL", "BOOT_RIGHT", "BOOT_LEFT")

SNOW_PRESET_DEFAULTS = {
    "ALPINE_POWDER": {
        "snow_preset": "POWDER", "density": 140.0, "wetness": 0.0, "wind_speed": 4.5,
        "wind_angle_deg": 22.0, "drift_amplitude_m": 0.48, "ice_halo": 0.35,
        "sky_look": "CRISP", "snowfall_density": 0.35, "spindrift_strength": 0.30,
    },
    "ARCTIC_ICE_HALO": {
        "snow_preset": "WINDBLOWN", "density": 290.0, "wetness": 0.0, "wind_speed": 8.0,
        "wind_angle_deg": 22.0, "drift_amplitude_m": 0.62, "ice_halo": 0.95,
        "sky_look": "CRISP", "snowfall_density": 0.20, "spindrift_strength": 0.65,
    },
    "BLIZZARD_WHITEOUT": {
        "snow_preset": "WINDBLOWN", "density": 240.0, "wetness": 0.05, "wind_speed": 18.0,
        "wind_angle_deg": 30.0, "drift_amplitude_m": 0.70, "ice_halo": 0.0,
        "sky_look": "WHITEOUT", "snowfall_density": 1.0, "spindrift_strength": 1.0,
    },
    "SKI_CORDUROY": {
        "snow_preset": "GROOMED", "density": 420.0, "wetness": 0.0, "wind_speed": 2.0,
        "wind_angle_deg": 0.0, "drift_amplitude_m": 0.15, "ice_halo": 0.25,
        "sky_look": "CLEAR", "snowfall_density": 0.0, "spindrift_strength": 0.0,
    },
    "THAWING_SLUSH": {
        "snow_preset": "SLUSH", "density": 520.0, "wetness": 0.82, "wind_speed": 2.5,
        "wind_angle_deg": 15.0, "drift_amplitude_m": 0.22, "ice_halo": 0.0,
        "sky_look": "OVERCAST", "snowfall_density": 0.10, "spindrift_strength": 0.0,
    },
}

DEFAULT_LAYERS = {name: True for name in SNOW_LAYER_NAMES}

STAMP_ITEM_SCHEMA = obj({
    "kind": enum(SNOW_STAMP_KINDS, "SPHERE"),
    "start": array(number(-10000.0, 10000.0), 3, 3, [0.0, 0.0, 0.15]),
    "end": nullable(array(number(-10000.0, 10000.0), 3, 3)),
    "radius": number(0.03, 5.0, 0.22),
    "yaw_deg": number(-360.0, 360.0, 0.0),
    "pressure": number(0.1, 4.0, 1.0),
})

SNOW_ENV_SCHEMA = obj({
    "operation": enum(SNOW_ENV_OPS, "SETUP"),
    "terrain_object": nullable(text(64)),
    "target_objects": array(text(64), 0, 64, []),
    "obstacle_objects": array(text(64), 0, 32, []),
    "preset": enum(SNOW_ENV_PRESETS, "ALPINE_POWDER"),
    "area_size_m": number(1.0, 500.0, 16.0),
    "track_resolution": integer(64, 1024, 256),
    "wind_angle_deg": nullable(number(-360.0, 360.0)),
    "wind_speed": nullable(number(0.0, 40.0)),
    "drift_amplitude_m": nullable(number(0.0, 4.0)),
    "snow_thickness_m": number(0.02, 2.0, 0.28),
    "snow_cap_thickness_m": number(0.01, 0.5, 0.08),
    "slope_max_deg": number(5.0, 85.0, 52.0),
    "ice_halo": nullable(number(0.0, 1.0)),
    "glint_scale": number(0.1, 10.0, 1.0),
    "snowfall_density": nullable(number(0.0, 1.0)),
    "spindrift_strength": nullable(number(0.0, 1.0)),
    "stamps": array(STAMP_ITEM_SCHEMA, 0, 64, []),
    "slump_steps": integer(0, 8, 2),
    "refill_amount": number(0.0, 1.0, 0.0),
    "layers": obj({k: boolean(True) for k in SNOW_LAYER_NAMES}, default={}),
    "seed": integer(0, 999999, 7),
}, required=("operation",))

SNOW_ENV_SCHEMAS = {"snow_env_ops": SNOW_ENV_SCHEMA}
SNOW_ENV_SCENE_KINDS = frozenset({"snow_env_ops"})
SNOW_ENV_CREATE_KINDS = frozenset()
SNOW_ENV_MUTATIONS = {"snow_env_ops": ("scene", "object", "mesh", "materials", "images", "world")}
SNOW_ENV_GEOMETRY_KEEPS = frozenset()
SNOW_ENV_NOTES = {
    "snow_env_ops": (
        "Layered realistic snow & winter environment studio (12 toggleable layers): "
        "SETUP builds aeolian snowdrifts/sastrugi/tree-wells, optical ShaderNodeTexAngeloSnow + chromatic crystal glints, "
        "22-deg ice halo sky, zero-bake GN snowfall/spindrift & 32-bit float RGBA track displacement; "
        "STAMP_TRACKS presses boot/wheel/sphere tracks with GPU/CPU slumping & rims; STEP_REFILL runs wind-sheltered refill; "
        "SNOW_CAP adds non-destructive GN snow blankets onto props; TOGGLE_LAYERS switches any of the 12 layers; INSPECT reads state."
    ),
}


def resolve_snow_env_config(params):
    """Merge preset defaults + explicit parameter overrides (pure Python, NO_NUMPY_OK)."""
    preset = str(params.get("preset") or "ALPINE_POWDER").upper()
    base = dict(SNOW_PRESET_DEFAULTS.get(preset, SNOW_PRESET_DEFAULTS["ALPINE_POWDER"]))
    for key in ("wind_angle_deg", "wind_speed", "drift_amplitude_m", "ice_halo",
                "snowfall_density", "spindrift_strength"):
        if params.get(key) is not None:
            base[key] = float(params[key])
    layers = dict(DEFAULT_LAYERS)
    if isinstance(params.get("layers"), dict):
        for k, v in params["layers"].items():
            if k in layers:
                layers[k] = bool(v)
    base["preset"] = preset
    base["layers"] = layers
    base["area_size_m"] = float(params.get("area_size_m", 16.0))
    base["track_resolution"] = int(params.get("track_resolution", 256))
    base["snow_thickness_m"] = float(params.get("snow_thickness_m", 0.28))
    base["snow_cap_thickness_m"] = float(params.get("snow_cap_thickness_m", 0.08))
    base["slope_max_deg"] = float(params.get("slope_max_deg", 52.0))
    base["glint_scale"] = float(params.get("glint_scale", 1.0))
    base["seed"] = int(params.get("seed", 7))
    return base
