# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts, presets, and validators for Angelo v3.3.0 Anime Hair HM & Live Ring Studio (NO_NUMPY_OK)."""

import math

from .hair_strand_spec import MutationPolicy

HM_PROP = "angelo_hair_hm_v1"
HM_LIGHT_GIZMO_PROP = "angelo_hair_hm_light_gizmo"
HM_GROUP_TAG = "angelo_hair_hm_group"

NORMAL_MODES = ("HYBRID_ANIME", "SPHERICAL_DOME", "CYLINDER_FLOW", "STRAND_SMOOTH")
STRAND_FIX_ACTIONS = ("RECOMPUTE", "SMOOTH", "FLIP", "DOME_PUSH")
RING_SHAPES = ("ZIGZAG", "WAVE", "SOFT_ARC", "DOUBLE_BAND", "CRYSTAL")
RING_BLENDS = ("MAX", "ADD", "MIX")
HM_SHADER_MODES = ("EEVEE_HM_CEL", "HYBRID_BSDF", "VRM_MTOON")
HM_OPERATIONS = (
    "GENERATE_ALL",
    "COMPUTE_NORMALS",
    "FIX_STRAND_NORMALS",
    "GENERATE_HM_MAP",
    "UPDATE_RING",
    "ADD_RING_LAYER",
    "SELECT_RING_LAYER",
    "REMOVE_RING_LAYER",
    "SET_LIGHT_GIZMO",
    "APPLY_HM_SHADER",
)
MAX_RING_LAYERS = 8

POLICY_HM_NORMALS = MutationPolicy(
    operation="hair_hm_normals",
    require_single_user_mesh=True,
)
POLICY_HM_STUDIO = MutationPolicy(
    operation="hair_hm_studio",
    modifies_materials=True,
    require_single_user_mesh=False,
    require_single_user_material=True,
)

RING_LAYER_PRESETS = {
    "DEFAULT": {
        "name": "Default",
        "shape": "ZIGZAG",
        "blend": "MAX",
        "visible": True,
        "band_v": 0.34,
        "thickness": 0.14,
        "wave": 0.22,
        "round_angle": 0.25,
        "jagged": 0.45,
        "sections": 10,
        "top_length": 0.55,
        "bottom_length": 0.45,
        "sharpness": 0.82,
        "fade_top": 0.14,
        "fade_bottom": 0.22,
        "tip_taper": 0.35,
        "intensity": 0.92,
        "light_follow": 0.55,
        "color": [0.96, 0.88, 1.0, 1.0],
    },
    "STRONGER": {
        "name": "Stronger",
        "shape": "ZIGZAG",
        "blend": "ADD",
        "visible": True,
        "band_v": 0.36,
        "thickness": 0.20,
        "wave": 0.32,
        "round_angle": 0.10,
        "jagged": 0.72,
        "sections": 14,
        "top_length": 0.72,
        "bottom_length": 0.60,
        "sharpness": 0.92,
        "fade_top": 0.10,
        "fade_bottom": 0.18,
        "tip_taper": 0.25,
        "intensity": 1.25,
        "light_follow": 0.65,
        "color": [1.0, 0.92, 0.98, 1.0],
    },
    "SOFT_HALO": {
        "name": "Soft Halo",
        "shape": "SOFT_ARC",
        "blend": "MAX",
        "visible": True,
        "band_v": 0.32,
        "thickness": 0.18,
        "wave": 0.15,
        "round_angle": 0.85,
        "jagged": 0.15,
        "sections": 6,
        "top_length": 0.40,
        "bottom_length": 0.35,
        "sharpness": 0.35,
        "fade_top": 0.22,
        "fade_bottom": 0.30,
        "tip_taper": 0.50,
        "intensity": 0.78,
        "light_follow": 0.45,
        "color": [0.98, 0.94, 1.0, 1.0],
    },
    "DOUBLE_HALO": {
        "name": "Double Halo",
        "shape": "DOUBLE_BAND",
        "blend": "MAX",
        "visible": True,
        "band_v": 0.35,
        "thickness": 0.12,
        "wave": 0.26,
        "round_angle": 0.30,
        "jagged": 0.40,
        "sections": 12,
        "top_length": 0.50,
        "bottom_length": 0.50,
        "sharpness": 0.84,
        "fade_top": 0.12,
        "fade_bottom": 0.20,
        "tip_taper": 0.35,
        "intensity": 0.95,
        "light_follow": 0.60,
        "color": [0.95, 0.92, 1.0, 1.0],
    },
    "CRYSTAL": {
        "name": "Crystal",
        "shape": "CRYSTAL",
        "blend": "ADD",
        "visible": True,
        "band_v": 0.38,
        "thickness": 0.15,
        "wave": 0.12,
        "round_angle": 0.05,
        "jagged": 0.85,
        "sections": 16,
        "top_length": 0.80,
        "bottom_length": 0.70,
        "sharpness": 0.95,
        "fade_top": 0.10,
        "fade_bottom": 0.16,
        "tip_taper": 0.20,
        "intensity": 1.15,
        "light_follow": 0.70,
        "color": [0.94, 0.97, 1.0, 1.0],
    },
}


def _finite(val, default, lo, hi):
    try:
        f = float(val)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(f):
        return float(default)
    return max(float(lo), min(float(hi), f))


def _rgba(val, default):
    if isinstance(val, (list, tuple)) and len(val) >= 3:
        r = _finite(val[0], default[0], 0.0, 1.0)
        g = _finite(val[1], default[1], 0.0, 1.0)
        b = _finite(val[2], default[2], 0.0, 1.0)
        a = _finite(val[3], default[3] if len(default) > 3 else 1.0, 0.0, 1.0) if len(val) >= 4 else 1.0
        return [round(r, 5), round(g, 5), round(b, 5), round(a, 5)]
    return [float(c) for c in default[:4]]


def default_ring_layer(preset="DEFAULT", *, name=None):
    key = str(preset or "DEFAULT").upper()
    base = dict(RING_LAYER_PRESETS.get(key, RING_LAYER_PRESETS["DEFAULT"]))
    base["color"] = list(base["color"])
    if name:
        base["name"] = str(name)[:48]
    return base


def normalize_ring_layer(raw, *, fallback_name="Default"):
    src = raw if isinstance(raw, dict) else {}
    d = RING_LAYER_PRESETS["DEFAULT"]
    shape = str(src.get("shape", d["shape"])).upper()
    if shape not in RING_SHAPES:
        shape = d["shape"]
    blend = str(src.get("blend", d["blend"])).upper()
    if blend not in RING_BLENDS:
        blend = d["blend"]
    name = str(src.get("name") or fallback_name).strip()[:48] or fallback_name
    return {
        "name": name,
        "shape": shape,
        "blend": blend,
        "visible": bool(src.get("visible", True)),
        "band_v": _finite(src.get("band_v"), d["band_v"], 0.05, 0.95),
        "thickness": _finite(src.get("thickness"), d["thickness"], 0.02, 0.45),
        "wave": _finite(src.get("wave"), d["wave"], 0.0, 1.0),
        "round_angle": _finite(src.get("round_angle"), d["round_angle"], 0.0, 1.0),
        "jagged": _finite(src.get("jagged"), d["jagged"], 0.0, 1.0),
        "sections": int(round(_finite(src.get("sections"), d["sections"], 2, 24))),
        "top_length": _finite(src.get("top_length"), d["top_length"], 0.0, 1.0),
        "bottom_length": _finite(src.get("bottom_length"), d["bottom_length"], 0.0, 1.0),
        "sharpness": _finite(src.get("sharpness"), d["sharpness"], 0.0, 1.0),
        "fade_top": _finite(src.get("fade_top"), d["fade_top"], 0.0, 1.0),
        "fade_bottom": _finite(src.get("fade_bottom"), d["fade_bottom"], 0.0, 1.0),
        "tip_taper": _finite(src.get("tip_taper"), d["tip_taper"], 0.0, 1.0),
        "intensity": _finite(src.get("intensity"), d["intensity"], 0.0, 2.0),
        "light_follow": _finite(src.get("light_follow"), d["light_follow"], 0.0, 1.0),
        "color": _rgba(src.get("color"), d["color"]),
    }


def default_hm_recipe():
    return {
        "schema_version": 1,
        "uv_map": "",
        "resolution": 512,
        "normal_mode": "HYBRID_ANIME",
        "shader_mode": "EEVEE_HM_CEL",
        "base_color": [0.32, 0.24, 0.64, 1.0],
        "shadow_color": [0.15, 0.11, 0.36, 1.0],
        "deep_shadow_color": [0.08, 0.06, 0.22, 1.0],
        "rim_color": [0.94, 0.88, 1.0, 1.0],
        "rim_strength": 0.26,
        "shadow_threshold": 0.48,
        "shadow_softness": 0.06,
        "hm_influence": 0.68,
        "cel_mix": 0.85,
        "shadow_bias": 0.50,
        "crevice_strength": 0.42,
        "edge_shadow": 0.30,
        "root_shadow": 0.18,
        "comb_freq": 18.0,
        "seed": 7,
        "light_gizmo": "",
        "light_dir": [0.42, -0.68, 0.60],
        "active_ring_layer": "Default",
        "ring_layers": [default_ring_layer("DEFAULT")],
        "images": {},
    }


def normalize_hm_recipe(raw):
    d = default_hm_recipe()
    src = raw if isinstance(raw, dict) else {}
    normal_mode = str(src.get("normal_mode", d["normal_mode"])).upper()
    if normal_mode not in NORMAL_MODES:
        normal_mode = d["normal_mode"]
    shader_mode = str(src.get("shader_mode", d["shader_mode"])).upper()
    if shader_mode not in HM_SHADER_MODES:
        shader_mode = d["shader_mode"]

    raw_layers = src.get("ring_layers")
    layers = []
    seen = set()
    if isinstance(raw_layers, list) and raw_layers:
        for idx, item in enumerate(raw_layers[:MAX_RING_LAYERS]):
            norm = normalize_ring_layer(item, fallback_name=f"Ring {idx + 1}")
            name = norm["name"]
            if name in seen:
                n = 2
                while f"{name} {n}" in seen:
                    n += 1
                norm["name"] = f"{name} {n}"[:48]
            seen.add(norm["name"])
            layers.append(norm)
    if not layers:
        layers = [default_ring_layer("DEFAULT")]

    active = str(src.get("active_ring_layer") or layers[0]["name"])
    if active not in {l["name"] for l in layers}:
        active = layers[0]["name"]

    ld = src.get("light_dir", d["light_dir"])
    if isinstance(ld, (list, tuple)) and len(ld) >= 3:
        lx, ly, lz = (_finite(ld[i], d["light_dir"][i], -10.0, 10.0) for i in range(3))
        ll = math.sqrt(lx * lx + ly * ly + lz * lz)
        light_dir = [round(lx / ll, 5), round(ly / ll, 5), round(lz / ll, 5)] if ll > 1e-6 else list(d["light_dir"])
    else:
        light_dir = list(d["light_dir"])

    return {
        "schema_version": 1,
        "uv_map": str(src.get("uv_map") or "")[:63],
        "resolution": int(round(_finite(src.get("resolution"), d["resolution"], 256, 2048))),
        "normal_mode": normal_mode,
        "shader_mode": shader_mode,
        "base_color": _rgba(src.get("base_color"), d["base_color"]),
        "shadow_color": _rgba(src.get("shadow_color"), d["shadow_color"]),
        "deep_shadow_color": _rgba(src.get("deep_shadow_color"), d["deep_shadow_color"]),
        "rim_color": _rgba(src.get("rim_color"), d["rim_color"]),
        "rim_strength": _finite(src.get("rim_strength"), d["rim_strength"], 0.0, 1.0),
        "shadow_threshold": _finite(src.get("shadow_threshold"), d["shadow_threshold"], 0.05, 0.95),
        "shadow_softness": _finite(src.get("shadow_softness"), d["shadow_softness"], 0.002, 0.50),
        "hm_influence": _finite(src.get("hm_influence"), d["hm_influence"], 0.0, 1.5),
        "cel_mix": _finite(src.get("cel_mix"), d["cel_mix"], 0.0, 1.0),
        "shadow_bias": _finite(src.get("shadow_bias"), d["shadow_bias"], 0.10, 0.90),
        "crevice_strength": _finite(src.get("crevice_strength"), d["crevice_strength"], 0.0, 1.0),
        "edge_shadow": _finite(src.get("edge_shadow"), d["edge_shadow"], 0.0, 0.85),
        "root_shadow": _finite(src.get("root_shadow"), d["root_shadow"], 0.0, 0.85),
        "comb_freq": _finite(src.get("comb_freq"), d["comb_freq"], 4.0, 64.0),
        "seed": int(round(_finite(src.get("seed"), d["seed"], 0, 65535))),
        "light_gizmo": str(src.get("light_gizmo") or "")[:63],
        "light_dir": light_dir,
        "active_ring_layer": active,
        "ring_layers": layers,
        "images": dict(src.get("images")) if isinstance(src.get("images"), dict) else {},
    }
