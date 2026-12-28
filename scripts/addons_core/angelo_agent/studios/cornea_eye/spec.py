# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema, presets & contract for ``cornea_eye_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import (
    NULLABLE_POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

CORNEA_EYE_OPS = (
    "INSPECT",
    "DETECT",
    "BUILD_PAIR",
    "APPLY_MATERIAL",
    "UPGRADE",
    "SET_IRIS_IMAGE",
    "BAKE_FALLBACK",
    "EXPORT_RUNTIME",
    "RESTORE",
)

EYE_FRAME_MODES = ("AUTO", "OBJECT", "UV")
EYE_TOPOLOGY_MODES = ("AUTO", "SINGLE_MESH", "DUAL_SHELL", "SLOT_SPLIT", "SEPARATE_OBJECTS")
EYE_PRESETS = (
    "HUMAN_HAZEL",
    "HUMAN_BLUE",
    "HUMAN_BROWN",
    "HUMAN_GREEN",
    "HUMAN_AMBER",
    "ANIME",
    "FELINE",
    "CANINE",
    "REPTILE",
    "GOAT",
    "CYBER",
)
EYE_PUPIL_SHAPES = ("ROUND", "SLIT_V", "SLIT_H")
EYE_RUNTIME_TARGETS = ("VRCHAT_BUILTIN", "UNITY_URP", "GODOT_4", "UE5", "THREE_TSL")
EYE_RUNTIME_TIERS = ("DESKTOP", "MOBILE")
EYE_SHADER_PROFILES = ("PHYSICAL", "RUNTIME_PREVIEW")
RECEIPT_MODES = ("SUMMARY", "FULL")

DEFAULT_EYE_DIMS_MM = {
    "eyeball_radius_mm": 12.0,
    "cornea_radius_mm": 7.8,
    "limbus_radius_mm": 5.85,
    "chamber_depth_mm": 3.2,
    "cornea_blend_mm": 0.30,
    "ipd_mm": 63.0,
}

# Calibrated linear-RGB anatomical & stylized eye presets (AgX / Filmic / real-time safe).
EYE_PRESET_SPECS = {
    "HUMAN_HAZEL": {
        "pupil_shape": "ROUND",
        "pupil_dilation": 0.34,
        "pupil_softness": 0.024,
        "ior": 1.376,
        "chamber_depth_mm": 3.2,
        "bowl_curvature": 0.55,
        "caustic_strength": 1.15,
        "eyeshine_strength": 0.14,
        "eyeshine_roughness": 0.24,
        "tapetum_color": (0.60, 0.05, 0.03),
        "iris_inner": (0.34, 0.21, 0.07),
        "iris_outer": (0.11, 0.20, 0.14),
        "limbal_color": (0.025, 0.04, 0.035),
        "sclera_color": (0.86, 0.83, 0.80),
        "sclera_redness": 0.22,
        "cornea_roughness": 0.025,
    },
    "HUMAN_BLUE": {
        "pupil_shape": "ROUND",
        "pupil_dilation": 0.33,
        "pupil_softness": 0.024,
        "ior": 1.376,
        "chamber_depth_mm": 3.2,
        "bowl_curvature": 0.58,
        "caustic_strength": 1.35,
        "eyeshine_strength": 0.15,
        "eyeshine_roughness": 0.24,
        "tapetum_color": (0.60, 0.05, 0.03),
        "iris_inner": (0.28, 0.42, 0.44),
        "iris_outer": (0.07, 0.22, 0.46),
        "limbal_color": (0.018, 0.045, 0.10),
        "sclera_color": (0.88, 0.85, 0.83),
        "sclera_redness": 0.20,
        "cornea_roughness": 0.022,
    },
    "HUMAN_BROWN": {
        "pupil_shape": "ROUND",
        "pupil_dilation": 0.35,
        "pupil_softness": 0.024,
        "ior": 1.376,
        "chamber_depth_mm": 3.2,
        "bowl_curvature": 0.52,
        "caustic_strength": 1.05,
        "eyeshine_strength": 0.12,
        "eyeshine_roughness": 0.25,
        "tapetum_color": (0.55, 0.04, 0.025),
        "iris_inner": (0.24, 0.12, 0.04),
        "iris_outer": (0.08, 0.035, 0.015),
        "limbal_color": (0.02, 0.01, 0.008),
        "sclera_color": (0.86, 0.82, 0.78),
        "sclera_redness": 0.24,
        "cornea_roughness": 0.025,
    },
    "HUMAN_GREEN": {
        "pupil_shape": "ROUND",
        "pupil_dilation": 0.34,
        "pupil_softness": 0.024,
        "ior": 1.376,
        "chamber_depth_mm": 3.2,
        "bowl_curvature": 0.56,
        "caustic_strength": 1.30,
        "eyeshine_strength": 0.15,
        "eyeshine_roughness": 0.24,
        "tapetum_color": (0.60, 0.05, 0.03),
        "iris_inner": (0.36, 0.28, 0.08),
        "iris_outer": (0.09, 0.29, 0.15),
        "limbal_color": (0.02, 0.055, 0.035),
        "sclera_color": (0.87, 0.84, 0.82),
        "sclera_redness": 0.20,
        "cornea_roughness": 0.024,
    },
    "HUMAN_AMBER": {
        "pupil_shape": "ROUND",
        "pupil_dilation": 0.34,
        "pupil_softness": 0.024,
        "ior": 1.376,
        "chamber_depth_mm": 3.2,
        "bowl_curvature": 0.56,
        "caustic_strength": 1.35,
        "eyeshine_strength": 0.18,
        "eyeshine_roughness": 0.24,
        "tapetum_color": (0.65, 0.10, 0.03),
        "iris_inner": (0.52, 0.30, 0.06),
        "iris_outer": (0.30, 0.14, 0.025),
        "limbal_color": (0.04, 0.02, 0.008),
        "sclera_color": (0.87, 0.84, 0.81),
        "sclera_redness": 0.22,
        "cornea_roughness": 0.024,
    },
    "ANIME": {
        "pupil_shape": "ROUND",
        "pupil_dilation": 0.36,
        "pupil_softness": 0.016,
        "ior": 1.36,
        "chamber_depth_mm": 3.8,
        "bowl_curvature": 0.72,
        "caustic_strength": 1.75,
        "eyeshine_strength": 0.35,
        "eyeshine_roughness": 0.20,
        "tapetum_color": (0.45, 0.72, 1.00),
        "iris_inner": (0.10, 0.52, 0.92),
        "iris_outer": (0.05, 0.16, 0.62),
        "limbal_color": (0.015, 0.025, 0.12),
        "sclera_color": (0.94, 0.93, 0.95),
        "sclera_redness": 0.05,
        "cornea_roughness": 0.016,
    },
    "FELINE": {
        "pupil_shape": "SLIT_V",
        "pupil_dilation": 0.28,
        "pupil_softness": 0.018,
        "ior": 1.376,
        "chamber_depth_mm": 3.6,
        "bowl_curvature": 0.65,
        "caustic_strength": 1.55,
        "eyeshine_strength": 1.40,
        "eyeshine_roughness": 0.18,
        "tapetum_color": (0.45, 0.90, 0.35),
        "iris_inner": (0.62, 0.54, 0.10),
        "iris_outer": (0.28, 0.42, 0.07),
        "limbal_color": (0.03, 0.04, 0.015),
        "sclera_color": (0.84, 0.80, 0.74),
        "sclera_redness": 0.16,
        "cornea_roughness": 0.018,
    },
    "CANINE": {
        "pupil_shape": "ROUND",
        "pupil_dilation": 0.38,
        "pupil_softness": 0.022,
        "ior": 1.376,
        "chamber_depth_mm": 3.5,
        "bowl_curvature": 0.60,
        "caustic_strength": 1.40,
        "eyeshine_strength": 1.25,
        "eyeshine_roughness": 0.20,
        "tapetum_color": (0.30, 0.70, 0.90),
        "iris_inner": (0.46, 0.26, 0.07),
        "iris_outer": (0.18, 0.09, 0.03),
        "limbal_color": (0.02, 0.015, 0.01),
        "sclera_color": (0.84, 0.81, 0.77),
        "sclera_redness": 0.18,
        "cornea_roughness": 0.020,
    },
    "REPTILE": {
        "pupil_shape": "SLIT_V",
        "pupil_dilation": 0.20,
        "pupil_softness": 0.015,
        "ior": 1.40,
        "chamber_depth_mm": 3.7,
        "bowl_curvature": 0.68,
        "caustic_strength": 1.65,
        "eyeshine_strength": 1.60,
        "eyeshine_roughness": 0.16,
        "tapetum_color": (0.95, 0.24, 0.06),
        "iris_inner": (0.85, 0.42, 0.06),
        "iris_outer": (0.42, 0.12, 0.02),
        "limbal_color": (0.05, 0.015, 0.008),
        "sclera_color": (0.72, 0.64, 0.48),
        "sclera_redness": 0.28,
        "cornea_roughness": 0.016,
    },
    "GOAT": {
        "pupil_shape": "SLIT_H",
        "pupil_dilation": 0.26,
        "pupil_softness": 0.018,
        "ior": 1.376,
        "chamber_depth_mm": 3.3,
        "bowl_curvature": 0.56,
        "caustic_strength": 1.25,
        "eyeshine_strength": 1.10,
        "eyeshine_roughness": 0.20,
        "tapetum_color": (0.42, 0.84, 0.72),
        "iris_inner": (0.64, 0.52, 0.18),
        "iris_outer": (0.40, 0.32, 0.10),
        "limbal_color": (0.04, 0.03, 0.015),
        "sclera_color": (0.84, 0.81, 0.75),
        "sclera_redness": 0.20,
        "cornea_roughness": 0.022,
    },
    "CYBER": {
        "pupil_shape": "ROUND",
        "pupil_dilation": 0.30,
        "pupil_softness": 0.012,
        "ior": 1.45,
        "chamber_depth_mm": 4.0,
        "bowl_curvature": 0.78,
        "caustic_strength": 1.90,
        "eyeshine_strength": 1.75,
        "eyeshine_roughness": 0.14,
        "tapetum_color": (0.12, 0.82, 1.00),
        "iris_inner": (0.06, 0.78, 0.96),
        "iris_outer": (0.04, 0.18, 0.44),
        "limbal_color": (0.01, 0.03, 0.07),
        "sclera_color": (0.76, 0.79, 0.84),
        "sclera_redness": 0.04,
        "cornea_roughness": 0.012,
    },
}

_RGB3 = array(number(0.0, 2.0), 3, 3)

CORNEA_EYE_SCHEMA = obj(
    {
        "operation": enum(CORNEA_EYE_OPS, "INSPECT"),
        "target_object": NULLABLE_POINTER,
        "eye_objects": array(text(64), 0, 4, []),
        "head_object": NULLABLE_POINTER,
        "name_prefix": nullable(text(48)),
        "frame": enum(EYE_FRAME_MODES, "AUTO"),
        "topology": enum(EYE_TOPOLOGY_MODES, "AUTO"),
        "preset": nullable(enum(EYE_PRESETS)),
        "shader_profile": nullable(enum(EYE_SHADER_PROFILES)),
        "pupil_shape": nullable(enum(EYE_PUPIL_SHAPES)),
        "pupil_dilation": nullable(number(0.0, 1.0)),
        "pupil_softness": nullable(number(0.002, 0.12)),
        "ior": nullable(number(1.0, 1.6)),
        "chamber_depth_mm": nullable(number(0.5, 8.0)),
        "bowl_curvature": nullable(number(0.0, 1.5)),
        "iris_inner": nullable(_RGB3),
        "iris_outer": nullable(_RGB3),
        "limbal_color": nullable(_RGB3),
        "tapetum_color": nullable(_RGB3),
        "sclera_color": nullable(_RGB3),
        "iris_image": nullable(text(128)),
        "iris_image_path": nullable(text(512)),
        "iris_image_weight": nullable(number(0.0, 1.0)),
        "iris_pupil_ref": nullable(number(0.05, 0.75)),
        "mirror_iris": nullable({"type": "boolean"}),
        "caustic_strength": nullable(number(0.0, 4.0)),
        "eyeshine_strength": nullable(number(0.0, 4.0)),
        "eyeshine_roughness": nullable(number(0.04, 0.65)),
        "sclera_redness": nullable(number(0.0, 1.0)),
        "cornea_roughness": nullable(number(0.005, 0.25)),
        "eyeball_radius_mm": nullable(number(4.0, 40.0)),
        "cornea_radius_mm": nullable(number(3.0, 30.0)),
        "limbus_radius_mm": nullable(number(2.0, 20.0)),
        "ipd_mm": number(20.0, 140.0, 63.0),
        "segments": integer(16, 96, 48),
        "parent_bones": boolean(False),
        "targets": array(enum(EYE_RUNTIME_TARGETS), 0, 5, []),
        "tier": enum(EYE_RUNTIME_TIERS, "DESKTOP"),
        "output_dir": nullable(text(512)),
        "dry_run": boolean(False),
        "bake_size": integer(128, 4096, 1024),
        "allow_shared_mesh": boolean(False),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    },
    required=("operation",),
)

CORNEA_EYE_SCHEMAS = {"cornea_eye_ops": CORNEA_EYE_SCHEMA}
CORNEA_EYE_SCENE_KINDS = {"cornea_eye_ops"}
CORNEA_EYE_MUTATIONS = {
    "cornea_eye_ops": ("scene", "object", "mesh", "materials", "images"),
}
CORNEA_EYE_GEOMETRY_KEEPS = frozenset()
CORNEA_EYE_NOTES = {
    "cornea_eye_ops": (
        "Use for real-time analytical cornea refraction, recessed concave iris caustics, tapetum-lucidum "
        "retro-reflection eyeshine, parametric anatomical eyeball pairs, GNM/avatar eye upgrades, portrait iris "
        "image binding, glTF/VRM/Quest fallback baking & MIT runtime shaders (VRChat Built-in, Unity URP, Godot 4, "
        "UE5, Three.js TSL) · Not for gaze/blink animation -> face_eye_motion."
    ),
}

_SCALAR_OVERRIDE_KEYS = (
    "pupil_shape",
    "pupil_dilation",
    "pupil_softness",
    "ior",
    "chamber_depth_mm",
    "bowl_curvature",
    "caustic_strength",
    "eyeshine_strength",
    "eyeshine_roughness",
    "sclera_redness",
    "cornea_roughness",
)
_COLOR_OVERRIDE_KEYS = ("iris_inner", "iris_outer", "limbal_color", "tapetum_color", "sclera_color")
_DIM_KEYS = ("eyeball_radius_mm", "cornea_radius_mm", "limbus_radius_mm")


def resolve_eye_params(params, *, base_params: dict | None = None):
    """Merge preset/existing material state with explicit nullable overrides (pure Python, NO_NUMPY_OK).

    - When ``base_params`` is given and ``params.get('preset')`` is ``None``, existing parameters
      (including preset, pupil shape, colors, dims, and ``iris_image_weight``) are preserved and
      only explicit non-``None`` fields in ``params`` overwrite them.
    - When ``params.get('preset')`` is explicitly specified, reset optical defaults to that preset
      before applying explicit non-``None`` overrides (preserving existing geometry dims & bound
      ``iris_image_weight`` unless explicitly overridden).
    """
    explicit_preset = params.get("preset")
    if base_params is not None and explicit_preset is None:
        base = dict(base_params)
        pk = str(base.get("preset") or "HUMAN_BLUE").upper()
        spec_def = EYE_PRESET_SPECS.get(pk, EYE_PRESET_SPECS["HUMAN_BLUE"])
        for k, v in spec_def.items():
            base.setdefault(k, v)
        base["preset"] = pk if pk in EYE_PRESET_SPECS else "HUMAN_BLUE"
    else:
        pk = str(explicit_preset or "HUMAN_BLUE").upper()
        base = dict(EYE_PRESET_SPECS.get(pk, EYE_PRESET_SPECS["HUMAN_BLUE"]))
        base["preset"] = pk if pk in EYE_PRESET_SPECS else "HUMAN_BLUE"
        if base_params is not None:
            for dk in _DIM_KEYS:
                if dk in base_params:
                    base[dk] = float(base_params[dk])
            for keep_k in ("iris_image_weight", "iris_pupil_ref", "mirror_iris", "shader_profile"):
                if keep_k in base_params:
                    base[keep_k] = base_params[keep_k]

    for key in _SCALAR_OVERRIDE_KEYS:
        val = params.get(key)
        if val is not None:
            base[key] = str(val).upper() if key == "pupil_shape" else float(val)
    for ckey in _COLOR_OVERRIDE_KEYS:
        val = params.get(ckey)
        if val is not None and len(val) == 3:
            base[ckey] = (float(val[0]), float(val[1]), float(val[2]))
        elif isinstance(base.get(ckey), list):
            base[ckey] = tuple(float(x) for x in base[ckey][:3])

    for dk in _DIM_KEYS:
        val = params.get(dk)
        if val is not None:
            base[dk] = float(val)
        else:
            base.setdefault(dk, float(DEFAULT_EYE_DIMS_MM[dk]))

    base["cornea_blend_mm"] = float(DEFAULT_EYE_DIMS_MM["cornea_blend_mm"])
    base["ipd_mm"] = float(params.get("ipd_mm") if params.get("ipd_mm") is not None else base.get("ipd_mm", DEFAULT_EYE_DIMS_MM["ipd_mm"]))
    base["iris_pupil_ref"] = float(
        params["iris_pupil_ref"] if params.get("iris_pupil_ref") is not None else base.get("iris_pupil_ref", 0.30)
    )
    if params.get("mirror_iris") is not None:
        base["mirror_iris"] = bool(params["mirror_iris"])
    else:
        base.setdefault("mirror_iris", False)

    prof = params.get("shader_profile")
    base["shader_profile"] = str(prof or base.get("shader_profile") or "PHYSICAL").upper()

    img_w = params.get("iris_image_weight")
    if img_w is not None:
        base["iris_image_weight"] = float(img_w)
    elif params.get("iris_image") or params.get("iris_image_path"):
        base["iris_image_weight"] = 1.0
    else:
        base.setdefault("iris_image_weight", 0.0)
    return base


__all__ = (
    "CORNEA_EYE_GEOMETRY_KEEPS",
    "CORNEA_EYE_MUTATIONS",
    "CORNEA_EYE_NOTES",
    "CORNEA_EYE_OPS",
    "CORNEA_EYE_SCENE_KINDS",
    "CORNEA_EYE_SCHEMA",
    "CORNEA_EYE_SCHEMAS",
    "DEFAULT_EYE_DIMS_MM",
    "EYE_FRAME_MODES",
    "EYE_PRESETS",
    "EYE_PRESET_SPECS",
    "EYE_PUPIL_SHAPES",
    "EYE_RUNTIME_TARGETS",
    "EYE_RUNTIME_TIERS",
    "EYE_SHADER_PROFILES",
    "EYE_TOPOLOGY_MODES",
    "resolve_eye_params",
)
