# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRM 1.0 (VRMC_vrm, VRMC_springBone, VRMC_materials_mtoon, VRMC_node_constraint, VRMC_vrm_animation)
and VRM 0.x (VRM 0.0) specification tables and contracts (NO_NUMPY_OK, no Blender).
"""

SPEC_VERSIONS = ("1.0", "0.0")
EXPORTER_VERSION = "Angelo-3.0.0"
VRM1_DEFAULT_LICENSE_URL = "https://vrm.dev/licenses/1.0/"

# --- Humanoid bones (55 canonical VRM 1.0 bones, parents before children) --------------------------------------------

HUMANOID_BONES = (
    # Torso & head
    ("hips", None, True, "Hips"),
    ("spine", "hips", True, "Spine"),
    ("chest", "spine", False, "Chest"),
    ("upperChest", "chest", False, "UpperChest"),
    ("neck", "upperChest", False, "Neck"),
    ("head", "neck", True, "Head"),
    ("leftEye", "head", False, "LeftEye"),
    ("rightEye", "head", False, "RightEye"),
    ("jaw", "head", False, "Jaw"),
    # Arms
    ("leftShoulder", "upperChest", False, "LeftShoulder"),
    ("leftUpperArm", "leftShoulder", True, "LeftUpperArm"),
    ("leftLowerArm", "leftUpperArm", True, "LeftLowerArm"),
    ("leftHand", "leftLowerArm", True, "LeftHand"),
    ("rightShoulder", "upperChest", False, "RightShoulder"),
    ("rightUpperArm", "rightShoulder", True, "RightUpperArm"),
    ("rightLowerArm", "rightUpperArm", True, "RightLowerArm"),
    ("rightHand", "rightLowerArm", True, "RightHand"),
    # Legs
    ("leftUpperLeg", "hips", True, "LeftUpperLeg"),
    ("leftLowerLeg", "leftUpperLeg", True, "LeftLowerLeg"),
    ("leftFoot", "leftLowerLeg", True, "LeftFoot"),
    ("leftToes", "leftFoot", False, "LeftToes"),
    ("rightUpperLeg", "hips", True, "RightUpperLeg"),
    ("rightLowerLeg", "rightUpperLeg", True, "RightLowerLeg"),
    ("rightFoot", "rightLowerLeg", True, "RightFoot"),
    ("rightToes", "rightFoot", False, "RightToes"),
    # Left fingers (VRM 1.0 thumb uses Metacarpal -> Proximal -> Distal)
    ("leftThumbMetacarpal", "leftHand", False, "LeftThumbMetacarpal"),
    ("leftThumbProximal", "leftThumbMetacarpal", False, "LeftThumbProximal"),
    ("leftThumbDistal", "leftThumbProximal", False, "LeftThumbDistal"),
    ("leftIndexProximal", "leftHand", False, "LeftIndexProximal"),
    ("leftIndexIntermediate", "leftIndexProximal", False, "LeftIndexIntermediate"),
    ("leftIndexDistal", "leftIndexIntermediate", False, "LeftIndexDistal"),
    ("leftMiddleProximal", "leftHand", False, "LeftMiddleProximal"),
    ("leftMiddleIntermediate", "leftMiddleProximal", False, "LeftMiddleIntermediate"),
    ("leftMiddleDistal", "leftMiddleIntermediate", False, "LeftMiddleDistal"),
    ("leftRingProximal", "leftHand", False, "LeftRingProximal"),
    ("leftRingIntermediate", "leftRingProximal", False, "LeftRingIntermediate"),
    ("leftRingDistal", "leftRingIntermediate", False, "LeftRingDistal"),
    ("leftLittleProximal", "leftHand", False, "LeftLittleProximal"),
    ("leftLittleIntermediate", "leftLittleProximal", False, "LeftLittleIntermediate"),
    ("leftLittleDistal", "leftLittleIntermediate", False, "LeftLittleDistal"),
    # Right fingers
    ("rightThumbMetacarpal", "rightHand", False, "RightThumbMetacarpal"),
    ("rightThumbProximal", "rightThumbMetacarpal", False, "RightThumbProximal"),
    ("rightThumbDistal", "rightThumbProximal", False, "RightThumbDistal"),
    ("rightIndexProximal", "rightHand", False, "RightIndexProximal"),
    ("rightIndexIntermediate", "rightIndexProximal", False, "RightIndexIntermediate"),
    ("rightIndexDistal", "rightIndexIntermediate", False, "RightIndexDistal"),
    ("rightMiddleProximal", "rightHand", False, "RightMiddleProximal"),
    ("rightMiddleIntermediate", "rightMiddleProximal", False, "RightMiddleIntermediate"),
    ("rightMiddleDistal", "rightMiddleIntermediate", False, "RightMiddleDistal"),
    ("rightRingProximal", "rightHand", False, "RightRingProximal"),
    ("rightRingIntermediate", "rightRingProximal", False, "RightRingIntermediate"),
    ("rightRingDistal", "rightRingIntermediate", False, "RightRingDistal"),
    ("rightLittleProximal", "rightHand", False, "RightLittleProximal"),
    ("rightLittleIntermediate", "rightLittleProximal", False, "RightLittleIntermediate"),
    ("rightLittleDistal", "rightLittleIntermediate", False, "RightLittleDistal"),
)

HUMANOID_BONE_NAMES = tuple(b[0] for b in HUMANOID_BONES)
HUMANOID_REQUIRED = tuple(b[0] for b in HUMANOID_BONES if b[2])
VRM0_HUMANOID_REQUIRED = HUMANOID_REQUIRED + ("chest", "neck")
HUMANOID_PARENT = {b[0]: b[1] for b in HUMANOID_BONES}
ROLE_TO_VRM1_BONE = {b[3]: b[0] for b in HUMANOID_BONES}
VRM1_BONE_TO_ROLE = {b[0]: b[3] for b in HUMANOID_BONES}

# Optional bones that require their direct parent bone to also be mapped when present.
HUMANOID_MANDATORY_PARENT = {
    "upperChest": "chest",
    "leftThumbProximal": "leftThumbMetacarpal",
    "leftThumbDistal": "leftThumbProximal",
    "rightThumbProximal": "rightThumbMetacarpal",
    "rightThumbDistal": "rightThumbProximal",
    "leftIndexIntermediate": "leftIndexProximal",
    "leftIndexDistal": "leftIndexIntermediate",
    "leftMiddleIntermediate": "leftMiddleProximal",
    "leftMiddleDistal": "leftMiddleIntermediate",
    "leftRingIntermediate": "leftRingProximal",
    "leftRingDistal": "leftRingIntermediate",
    "leftLittleIntermediate": "leftLittleProximal",
    "leftLittleDistal": "leftLittleIntermediate",
    "rightIndexIntermediate": "rightIndexProximal",
    "rightIndexDistal": "rightIndexIntermediate",
    "rightMiddleIntermediate": "rightMiddleProximal",
    "rightMiddleDistal": "rightMiddleIntermediate",
    "rightRingIntermediate": "rightRingProximal",
    "rightRingDistal": "rightRingIntermediate",
    "rightLittleIntermediate": "rightLittleProximal",
    "rightLittleDistal": "rightLittleIntermediate",
}


def required_humanoid_bones(spec_version="1.0"):
    return VRM0_HUMANOID_REQUIRED if str(spec_version) == "0.0" else HUMANOID_REQUIRED

# VRM 0.x renames thumb bones (no Metacarpal; uses Proximal -> Intermediate -> Distal).
VRM1_TO_VRM0_BONE = {
    "leftThumbMetacarpal": "leftThumbProximal",
    "leftThumbProximal": "leftThumbIntermediate",
    "leftThumbDistal": "leftThumbDistal",
    "rightThumbMetacarpal": "rightThumbProximal",
    "rightThumbProximal": "rightThumbIntermediate",
    "rightThumbDistal": "rightThumbDistal",
}
VRM0_TO_VRM1_BONE = {v: k for k, v in VRM1_TO_VRM0_BONE.items()}
VRM0_BONE_NAMES = tuple(VRM1_TO_VRM0_BONE.get(name, name) for name in HUMANOID_BONE_NAMES)


def vrm0_bone_name(vrm1_name):
    return VRM1_TO_VRM0_BONE.get(vrm1_name, vrm1_name)


def vrm1_bone_name(name):
    if name in HUMANOID_PARENT:
        return name
    return VRM0_TO_VRM1_BONE.get(name)


def vrm0_to_vrm1_bone_name(name):
    """Translate a VRM 0.x humanoid bone name to VRM 1.0, resolving thumb shift before identity lookup."""
    if name in VRM0_TO_VRM1_BONE:
        return VRM0_TO_VRM1_BONE[name]
    if name in HUMANOID_PARENT:
        return name
    return None


def required_ancestors(vrm1_bone):
    """Ancestor chain from immediate parent up to hips (VRM allows skipping optional bones like chest/neck/shoulder)."""
    out = []
    cur = HUMANOID_PARENT.get(vrm1_bone)
    while cur is not None:
        out.append(cur)
        cur = HUMANOID_PARENT.get(cur)
    return tuple(out)


# --- Expressions / BlendShape presets --------------------------------------------------------------------------------

VRM1_EXPRESSION_PRESETS = (
    "happy", "angry", "sad", "relaxed", "surprised",
    "aa", "ih", "ou", "ee", "oh",
    "blink", "blinkLeft", "blinkRight",
    "lookUp", "lookDown", "lookLeft", "lookRight",
    "neutral",
)

VRM1_TO_VRM0_PRESET = {
    "happy": "joy",
    "angry": "angry",
    "sad": "sorrow",
    "relaxed": "fun",
    "surprised": "unknown",   # VRM 0.0 spec has no surprised preset; exported as custom group named "Surprised"
    "aa": "a",
    "ih": "i",
    "ou": "u",
    "ee": "e",
    "oh": "o",
    "blink": "blink",
    "blinkLeft": "blink_l",
    "blinkRight": "blink_r",
    "lookUp": "lookup",
    "lookDown": "lookdown",
    "lookLeft": "lookleft",
    "lookRight": "lookright",
    "neutral": "neutral",
}

VRM0_EXPRESSION_PRESETS = frozenset({
    "neutral", "a", "i", "u", "e", "o", "blink", "joy", "angry", "sorrow", "fun",
    "lookup", "lookdown", "lookleft", "lookright", "blink_l", "blink_r", "unknown",
})

EXPRESSION_OVERRIDE_TYPES = ("none", "block", "blend")

# Official 52 ARKit blendshape names (matching Angelo's face_rig_spec.SHAPES).
ARKIT_52_SHAPES = (
    "eyeBlinkLeft", "eyeLookDownLeft", "eyeLookInLeft", "eyeLookOutLeft", "eyeLookUpLeft",
    "eyeSquintLeft", "eyeWideLeft", "eyeBlinkRight", "eyeLookDownRight", "eyeLookInRight",
    "eyeLookOutRight", "eyeLookUpRight", "eyeSquintRight", "eyeWideRight",
    "jawForward", "jawLeft", "jawRight", "jawOpen", "mouthClose", "mouthFunnel", "mouthPucker",
    "mouthLeft", "mouthRight", "mouthSmileLeft", "mouthSmileRight", "mouthFrownLeft", "mouthFrownRight",
    "mouthDimpleLeft", "mouthDimpleRight", "mouthStretchLeft", "mouthStretchRight",
    "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
    "mouthPressLeft", "mouthPressRight", "mouthLowerDownLeft", "mouthLowerDownRight",
    "mouthUpperUpLeft", "mouthUpperUpRight",
    "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "noseSneerLeft", "noseSneerRight", "tongueOut",
)
ARKIT_52_SET = frozenset(ARKIT_52_SHAPES)

# Composite ARKit recipes when a character uses Angelo's 52 ARKit face shapes instead of pre-authored VRM shapes.
ARKIT_TO_VRM_RECIPES = {
    "aa": (("jawOpen", 0.75),),
    "ih": (("mouthStretchLeft", 0.6), ("mouthStretchRight", 0.6), ("jawOpen", 0.2)),
    "ou": (("mouthPucker", 0.75), ("jawOpen", 0.3)),
    "ee": (("mouthSmileLeft", 0.5), ("mouthSmileRight", 0.5), ("jawOpen", 0.3)),
    "oh": (("mouthFunnel", 0.75), ("jawOpen", 0.55)),
    "blink": (("eyeBlinkLeft", 1.0), ("eyeBlinkRight", 1.0)),
    "blinkLeft": (("eyeBlinkLeft", 1.0),),
    "blinkRight": (("eyeBlinkRight", 1.0),),
    "happy": (("mouthSmileLeft", 0.8), ("mouthSmileRight", 0.8), ("cheekSquintLeft", 0.4), ("cheekSquintRight", 0.4)),
    "angry": (("browDownLeft", 0.8), ("browDownRight", 0.8), ("mouthFrownLeft", 0.5), ("mouthFrownRight", 0.5)),
    "sad": (("browInnerUp", 0.8), ("mouthFrownLeft", 0.7), ("mouthFrownRight", 0.7)),
    "relaxed": (("mouthSmileLeft", 0.4), ("mouthSmileRight", 0.4), ("eyeSquintLeft", 0.35), ("eyeSquintRight", 0.35)),
    "surprised": (("eyeWideLeft", 0.8), ("eyeWideRight", 0.8), ("browInnerUp", 0.7), ("jawOpen", 0.55)),
    "lookUp": (("eyeLookUpLeft", 1.0), ("eyeLookUpRight", 1.0)),
    "lookDown": (("eyeLookDownLeft", 1.0), ("eyeLookDownRight", 1.0)),
    "lookLeft": (("eyeLookOutLeft", 1.0), ("eyeLookInRight", 1.0)),
    "lookRight": (("eyeLookInLeft", 1.0), ("eyeLookOutRight", 1.0)),
}

# --- License & permissions enums -------------------------------------------------------------------------------------

VRM1_AVATAR_PERMISSIONS = ("onlyAuthor", "onlySeparatelyLicensedPerson", "everyone")
VRM1_COMMERCIAL_USAGE = ("personalNonProfit", "personalProfit", "corporation")
VRM1_CREDIT_NOTATION = ("required", "unnecessary")
VRM1_MODIFICATION = ("prohibited", "allowModification", "allowModificationRedistribution")

VRM0_ALLOWED_USER = ("OnlyAuthor", "ExplicitlyLicensedPerson", "Everyone")
VRM0_ALLOW_DISALLOW = ("Disallow", "Allow")
VRM0_LICENSE_NAMES = (
    "Redistribution_Prohibited", "CC0", "CC_BY", "CC_BY_NC", "CC_BY_SA",
    "CC_BY_NC_SA", "CC_BY_ND", "CC_BY_NC_ND", "Other",
)

VRM1_TO_VRM0_AVATAR_PERMISSION = {
    "onlyAuthor": "OnlyAuthor",
    "onlySeparatelyLicensedPerson": "ExplicitlyLicensedPerson",
    "everyone": "Everyone",
}
VRM0_TO_VRM1_AVATAR_PERMISSION = {v: k for k, v in VRM1_TO_VRM0_AVATAR_PERMISSION.items()}
VRM1_TO_VRM0_COMMERCIAL = {
    "personalNonProfit": "Disallow",
    "personalProfit": "Allow",
    "corporation": "Allow",
}
VRM0_TO_VRM1_COMMERCIAL = {
    "Disallow": "personalNonProfit",
    "Allow": "personalProfit",
}

FIRST_PERSON_TYPES_VRM1 = ("auto", "both", "thirdPersonOnly", "firstPersonOnly")
FIRST_PERSON_TO_VRM0 = {
    "auto": "Auto",
    "both": "Both",
    "thirdPersonOnly": "ThirdPersonOnly",
    "firstPersonOnly": "FirstPersonOnly",
}
VRM0_TO_FIRST_PERSON = {v: k for k, v in FIRST_PERSON_TO_VRM0.items()}

LOOKAT_TYPES_VRM1 = ("bone", "expression")
LOOKAT_TO_VRM0 = {"bone": "Bone", "expression": "BlendShape"}
VRM0_TO_LOOKAT = {v: k for k, v in LOOKAT_TO_VRM0.items()}

MTOON_OUTLINE_MODES = ("none", "worldCoordinates", "screenCoordinates")
MTOON_OUTLINE_TO_VRM0_INT = {"none": 0.0, "worldCoordinates": 1.0, "screenCoordinates": 2.0}
VRM0_INT_TO_MTOON_OUTLINE = {0: "none", 1: "worldCoordinates", 2: "screenCoordinates"}

SPRING_COLLIDER_SHAPES = ("sphere", "capsule")
NODE_CONSTRAINT_ROLL_AXES = ("X", "Y", "Z")
NODE_CONSTRAINT_AIM_AXES = ("PositiveX", "NegativeX", "PositiveY", "NegativeY", "PositiveZ", "NegativeZ")

# --- Default metadata & MToon values ---------------------------------------------------------------------------------

DEFAULT_META = {
    "name": "Avatar",
    "version": "1.0",
    "authors": ["Author"],
    "copyrightInformation": "",
    "contactInformation": "",
    "references": [],
    "thirdPartyLicenses": "",
    "licenseUrl": VRM1_DEFAULT_LICENSE_URL,
    "avatarPermission": "onlyAuthor",
    "allowExcessivelyViolentUsage": False,
    "allowExcessivelySexualUsage": False,
    "commercialUsage": "personalNonProfit",
    "allowPoliticalOrReligiousUsage": False,
    "allowAntisocialOrHateUsage": False,
    "creditNotation": "required",
    "allowRedistribution": False,
    "modification": "prohibited",
    "otherLicenseUrl": "",
    "vrm0LicenseName": "Redistribution_Prohibited",
}

# Official VRMC_materials_mtoon 1.0 JSON schema wire defaults (used strictly on import parsing).
MTOON1_SPEC_DEFAULTS = {
    "enabled": True,
    "unlit": False,
    "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
    "shadeColorFactor": [0.0, 0.0, 0.0],
    "shadingShiftFactor": 0.0,
    "shadingToonyFactor": 0.9,
    "giEqualizationFactor": 0.9,
    "matcapFactor": [1.0, 1.0, 1.0],
    "parametricRimColorFactor": [0.0, 0.0, 0.0],
    "parametricRimFresnelPowerFactor": 5.0,
    "parametricRimLiftFactor": 0.0,
    "rimLightingMixFactor": 1.0,
    "outlineWidthMode": "none",
    "outlineWidthFactor": 0.0,
    "outlineColorFactor": [0.0, 0.0, 0.0],
    "outlineLightingMixFactor": 1.0,
    "transparentWithZWrite": False,
    "renderQueueOffsetNumber": 0,
    "doubleSided": False,
    "alphaMode": "OPAQUE",
    "alphaCutoff": 0.5,
    "emissiveFactor": [0.0, 0.0, 0.0],
    "emissiveStrength": 1.0,
    "shadingShiftTextureScale": 1.0,
    "uvAnimationScrollXSpeedFactor": 0.0,
    "uvAnimationScrollYSpeedFactor": 0.0,
    "uvAnimationRotationSpeedFactor": 0.0,
}

# Artist-friendly defaults for newly authored Angelo MToon materials.
DEFAULT_MTOON = {
    "enabled": True,
    "unlit": False,
    "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
    "shadeColorFactor": [0.75, 0.72, 0.78],
    "shadingShiftFactor": -0.1,
    "shadingToonyFactor": 0.85,
    "giEqualizationFactor": 0.9,
    "matcapFactor": [1.0, 1.0, 1.0],
    "parametricRimColorFactor": [0.0, 0.0, 0.0],
    "parametricRimFresnelPowerFactor": 5.0,
    "parametricRimLiftFactor": 0.0,
    "rimLightingMixFactor": 1.0,
    "outlineWidthMode": "none",
    "outlineWidthFactor": 0.0,
    "outlineColorFactor": [0.0, 0.0, 0.0],
    "outlineLightingMixFactor": 1.0,
    "transparentWithZWrite": False,
    "renderQueueOffsetNumber": 0,
    "doubleSided": False,
    "alphaMode": "OPAQUE",
    "alphaCutoff": 0.5,
    "emissiveFactor": [0.0, 0.0, 0.0],
    "emissiveStrength": 1.0,
    "shadingShiftTextureScale": 1.0,
    "uvAnimationScrollXSpeedFactor": 0.0,
    "uvAnimationScrollYSpeedFactor": 0.0,
    "uvAnimationRotationSpeedFactor": 0.0,
}

DEFAULT_LOOKAT = {
    "offsetFromHeadBone": [0.0, 0.06, 0.0],
    "type": "bone",
    "rangeMapHorizontalInner": {"inputMaxValue": 90.0, "outputScale": 10.0},
    "rangeMapHorizontalOuter": {"inputMaxValue": 90.0, "outputScale": 10.0},
    "rangeMapVerticalDown": {"inputMaxValue": 90.0, "outputScale": 10.0},
    "rangeMapVerticalUp": {"inputMaxValue": 90.0, "outputScale": 10.0},
}


def srgb_to_linear(value):
    c = max(0.0, min(1.0, float(value)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb(value):
    c = max(0.0, min(1.0, float(value)))
    return c * 12.92 if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055


def default_shade_linear(base_linear_rgb):
    """Cool anime-friendly shadow tint derived from a linear RGB base color."""
    r, g, b = (max(0.0, min(1.0, float(c))) for c in base_linear_rgb[:3])
    return [round(r * 0.58, 5), round(g * 0.52, 5), round(min(1.0, b * 0.66 + 0.015), 5)]


def mtoon1_to_vrm0_params(shading_shift_1, shading_toony_1, gi_equalization_1):
    """Convert MToon 1.0 ``(shadingShiftFactor, shadingToonyFactor, giEqualizationFactor)`` to VRM 0.x
    ``(_ShadeShift, _ShadeToony, _IndirectLightIntensity)`` per UniVRM / VRM-Addon-for-Blender specification.
    """
    s1 = max(-1.0, min(1.0, float(shading_shift_1)))
    t1 = max(0.0, min(1.0, float(shading_toony_1)))
    g1 = max(0.0, min(1.0, float(gi_equalization_1)))
    min_v = max(-1.0, min(1.0, -s1 - (1.0 - t1)))
    max_v = max(-1.0, min(1.0, -s1 + (1.0 - t1)))
    shade_shift_0 = min_v
    denom = 1.0 - min_v
    shade_toony_0 = max(0.0, min(1.0, (1.0 - max_v) / denom)) if denom > 1e-6 else 1.0
    indirect_light_0 = max(0.0, min(1.0, 1.0 - g1))
    return shade_shift_0, shade_toony_0, indirect_light_0


def vrm0_to_mtoon1_params(shade_shift_0, shade_toony_0, indirect_light_0):
    """Inverse of ``mtoon1_to_vrm0_params`` on the unclamped domain: VRM 0.x
    ``(_ShadeShift, _ShadeToony, _IndirectLightIntensity)`` -> MToon 1.0
    ``(shadingShiftFactor, shadingToonyFactor, giEqualizationFactor)``.
    """
    s0 = max(-1.0, min(1.0, float(shade_shift_0)))
    t0 = max(0.0, min(1.0, float(shade_toony_0)))
    ind0 = max(0.0, min(1.0, float(indirect_light_0)))
    min_v = s0
    max_v = min_v + (1.0 - t0) * (1.0 - min_v)
    shading_shift_1 = max(-1.0, min(1.0, -0.5 * (min_v + max_v)))
    shading_toony_1 = max(0.0, min(1.0, 1.0 - 0.5 * (max_v - min_v)))
    gi_equalization_1 = max(0.0, min(1.0, 1.0 - ind0))
    return shading_shift_1, shading_toony_1, gi_equalization_1


def _clamp_rgb(vec, default=(1.0, 1.0, 1.0)):
    if not isinstance(vec, (list, tuple)) or len(vec) < 3:
        return [float(c) for c in default[:3]]
    return [max(0.0, min(1.0, float(vec[i]))) for i in range(3)]


def _clamp_rgba(vec, default=(1.0, 1.0, 1.0, 1.0)):
    if not isinstance(vec, (list, tuple)) or len(vec) < 3:
        return [float(c) for c in default[:4]]
    a = float(vec[3]) if len(vec) >= 4 else float(default[3])
    return [max(0.0, min(1.0, float(vec[0]))), max(0.0, min(1.0, float(vec[1]))),
            max(0.0, min(1.0, float(vec[2]))), max(0.0, min(1.0, a))]


def _hdr_srgb_to_linear_and_strength(vec, default=(0.0, 0.0, 0.0)):
    """Decode sRGB color that may carry HDR values (>1.0) into ``(linear_rgb_0_1, strength)``."""
    if not isinstance(vec, (list, tuple)) or len(vec) < 3:
        return [float(c) for c in default[:3]], 1.0
    raw = [max(0.0, float(vec[i])) for i in range(3)]
    peak = max(raw)
    if peak <= 1.0:
        return [srgb_to_linear(c) for c in raw], 1.0
    # Normalize by peak in sRGB/linear consistently for HDR emission.
    lin = [srgb_to_linear(c / peak) for c in raw]
    return lin, peak


def parse_vrm1_mtoon_material(mat_doc):
    """Parse a glTF material dict for ``VRMC_materials_mtoon`` / ``KHR_materials_unlit`` using exact wire defaults.

    Returns ``None`` for standard glTF PBR materials that declare neither extension.
    """
    if not isinstance(mat_doc, dict):
        return None
    exts = mat_doc.get("extensions") or {}
    pbr = mat_doc.get("pbrMetallicRoughness") or {}
    base_tex_idx = (pbr.get("baseColorTexture") or {}).get("index")
    em_tex_idx = (mat_doc.get("emissiveTexture") or {}).get("index")
    em_strength = float(((exts.get("KHR_materials_emissive_strength") or {}).get("emissiveStrength", 1.0)))
    base_rgba = _clamp_rgba(pbr.get("baseColorFactor"), (1.0, 1.0, 1.0, 1.0))
    alpha_mode = str(mat_doc.get("alphaMode") or "OPAQUE")
    if alpha_mode not in ("OPAQUE", "MASK", "BLEND"):
        alpha_mode = "OPAQUE"
    alpha_cutoff = max(0.0, min(1.0, float(mat_doc.get("alphaCutoff", 0.5))))
    double_sided = bool(mat_doc.get("doubleSided", False))
    emissive_lin = _clamp_rgb(mat_doc.get("emissiveFactor"), (0.0, 0.0, 0.0))

    mt = exts.get("VRMC_materials_mtoon")
    is_unlit = "KHR_materials_unlit" in exts
    if not isinstance(mt, dict):
        if is_unlit:
            return {
                "enabled": False,
                "unlit": True,
                "baseColorFactor": base_rgba,
                "alphaMode": alpha_mode,
                "alphaCutoff": alpha_cutoff,
                "doubleSided": double_sided,
                "emissiveFactor": emissive_lin,
                "emissiveStrength": em_strength,
                "textures": {"emissive_texture": em_tex_idx if isinstance(em_tex_idx, int) else None},
            }
        return None

    def _tex_idx(field):
        rec = mt.get(field)
        idx = rec.get("index") if isinstance(rec, dict) else None
        return int(idx) if isinstance(idx, int) and idx >= 0 else None

    raw_shade_ti = _tex_idx("shadeMultiplyTexture")
    shade_uses_base_tex = bool(raw_shade_ti is not None and raw_shade_ti == base_tex_idx)
    shade_ti = None if shade_uses_base_tex else raw_shade_ti

    shift_tex_rec = mt.get("shadingShiftTexture")
    shift_ti = _tex_idx("shadingShiftTexture")
    shift_tex_scale = float(shift_tex_rec.get("scale", 1.0)) if isinstance(shift_tex_rec, dict) else 1.0

    om = str(mt.get("outlineWidthMode") or MTOON1_SPEC_DEFAULTS["outlineWidthMode"])
    if om not in MTOON_OUTLINE_MODES:
        om = "none"
    sd = MTOON1_SPEC_DEFAULTS
    return {
        "enabled": True,
        "unlit": False,
        "baseColorFactor": base_rgba,
        "alphaMode": alpha_mode,
        "alphaCutoff": alpha_cutoff,
        "doubleSided": double_sided,
        "emissiveFactor": emissive_lin,
        "emissiveStrength": em_strength,
        "shadeColorFactor": _clamp_rgb(mt.get("shadeColorFactor"), sd["shadeColorFactor"]),
        "shadeUsesBaseTexture": shade_uses_base_tex,
        "shadingShiftFactor": max(-1.0, min(1.0, float(mt.get("shadingShiftFactor", sd["shadingShiftFactor"])))),
        "shadingShiftTextureScale": shift_tex_scale,
        "shadingToonyFactor": max(0.0, min(1.0, float(mt.get("shadingToonyFactor", sd["shadingToonyFactor"])))),
        "giEqualizationFactor": max(0.0, min(1.0, float(mt.get("giEqualizationFactor", sd["giEqualizationFactor"])))),
        "parametricRimColorFactor": _clamp_rgb(mt.get("parametricRimColorFactor"), sd["parametricRimColorFactor"]),
        "parametricRimFresnelPowerFactor": max(0.0, min(100.0, float(mt.get("parametricRimFresnelPowerFactor", sd["parametricRimFresnelPowerFactor"])))),
        "parametricRimLiftFactor": max(-1.0, min(1.0, float(mt.get("parametricRimLiftFactor", sd["parametricRimLiftFactor"])))),
        "rimLightingMixFactor": max(0.0, min(1.0, float(mt.get("rimLightingMixFactor", sd["rimLightingMixFactor"])))),
        "matcapFactor": _clamp_rgb(mt.get("matcapFactor"), sd["matcapFactor"]),
        "outlineWidthMode": om,
        "outlineWidthFactor": max(0.0, min(0.1, float(mt.get("outlineWidthFactor", sd["outlineWidthFactor"])))),
        "outlineColorFactor": _clamp_rgb(mt.get("outlineColorFactor"), sd["outlineColorFactor"]),
        "outlineLightingMixFactor": max(0.0, min(1.0, float(mt.get("outlineLightingMixFactor", sd["outlineLightingMixFactor"])))),
        "transparentWithZWrite": bool(mt.get("transparentWithZWrite", sd["transparentWithZWrite"])),
        "renderQueueOffsetNumber": max(-9, min(9, int(mt.get("renderQueueOffsetNumber", sd["renderQueueOffsetNumber"])))),
        "uvAnimationScrollXSpeedFactor": float(mt.get("uvAnimationScrollXSpeedFactor", 0.0)),
        "uvAnimationScrollYSpeedFactor": float(mt.get("uvAnimationScrollYSpeedFactor", 0.0)),
        "uvAnimationRotationSpeedFactor": float(mt.get("uvAnimationRotationSpeedFactor", 0.0)),
        "textures": {
            "shade_texture": shade_ti,
            "shading_shift_texture": shift_ti,
            "matcap_texture": _tex_idx("matcapTexture"),
            "rim_texture": _tex_idx("rimMultiplyTexture"),
            "outline_texture": _tex_idx("outlineWidthMultiplyTexture"),
            "uv_anim_mask_texture": _tex_idx("uvAnimationMaskTexture"),
            "emissive_texture": em_tex_idx if isinstance(em_tex_idx, int) and em_tex_idx >= 0 else None,
        },
    }


def parse_vrm0_mtoon_material(mat_prop, *, base_tex_idx=None, mat_doc=None):
    """Parse a VRM 0.x ``materialProperties`` entry into canonical MToon 1.0 linear config."""
    if not isinstance(mat_prop, dict):
        return None
    shader = str(mat_prop.get("shader") or "")
    fp = mat_prop.get("floatProperties") or {}
    vp = mat_prop.get("vectorProperties") or {}
    tp = mat_prop.get("textureProperties") or {}
    if shader == "VRM_USE_GLTFSHADER":
        return {"enabled": False, "unlit": False, "textures": {}}
    if shader.startswith("VRM/Unlit"):
        col_s = _clamp_rgba(vp.get("_Color"), (1.0, 1.0, 1.0, 1.0))
        base_lin = [srgb_to_linear(col_s[0]), srgb_to_linear(col_s[1]), srgb_to_linear(col_s[2]), col_s[3]]
        am = "OPAQUE"
        zwrite = False
        if "Cutout" in shader:
            am = "MASK"
        elif "Transparent" in shader:
            am = "BLEND"
            zwrite = "ZWrite" in shader
        return {
            "enabled": False,
            "unlit": True,
            "baseColorFactor": base_lin,
            "alphaMode": am,
            "alphaCutoff": max(0.0, min(1.0, float(fp.get("_Cutoff", 0.5)))),
            "transparentWithZWrite": zwrite,
            "textures": {},
        }
    if shader != "VRM/MToon":
        return None

    s1, t1, g1 = vrm0_to_mtoon1_params(
        fp.get("_ShadeShift", 0.0),
        fp.get("_ShadeToony", 0.9),
        fp.get("_IndirectLightIntensity", 0.1),
    )
    col_s = _clamp_rgba(vp.get("_Color"), (1.0, 1.0, 1.0, 1.0))
    base_lin = [srgb_to_linear(col_s[0]), srgb_to_linear(col_s[1]), srgb_to_linear(col_s[2]), col_s[3]]
    sc_srgb = _clamp_rgb(vp.get("_ShadeColor"), (0.97, 0.81, 0.86))
    shade_lin = [srgb_to_linear(c) for c in sc_srgb]
    # Per Blender VRM Add-on vrm0_importer.py, _RimColor & _EmissionColor in VRM 0.x are sRGB.
    rim_srgb = _clamp_rgb(vp.get("_RimColor"), (0.0, 0.0, 0.0))
    rim_lin = [srgb_to_linear(c) for c in rim_srgb]
    em_lin, em_strength = _hdr_srgb_to_linear_and_strength(vp.get("_EmissionColor"), (0.0, 0.0, 0.0))
    ol_srgb = _clamp_rgb(vp.get("_OutlineColor"), (0.0, 0.0, 0.0))
    ol_lin = [srgb_to_linear(c) for c in ol_srgb]

    om_int = int(round(float(fp.get("_OutlineWidthMode", 0.0))))
    om = VRM0_INT_TO_MTOON_OUTLINE.get(om_int, "none")
    # Per Blender VRM Add-on: worldCoordinates scales by 1/100; screenCoordinates scales by 1/200.
    ow_div = 200.0 if om == "screenCoordinates" else 100.0
    ow = max(0.0, min(0.1, float(fp.get("_OutlineWidth", 0.0)) / ow_div))

    blend_mode = int(round(float(fp.get("_BlendMode", 0.0))))
    alpha_mode = {0: "OPAQUE", 1: "MASK", 2: "BLEND", 3: "BLEND"}.get(blend_mode, "OPAQUE")
    zwrite = blend_mode == 3
    rq_raw = int(mat_prop.get("renderQueue", 2000))
    rq_base = {0: 2000, 1: 2450, 2: 3000, 3: 2501}.get(blend_mode, 2000)
    rq_off = max(-9, min(9, rq_raw - rq_base))
    cull_mode = int(round(float(fp.get("_CullMode", 2.0))))
    double_sided = cull_mode == 0

    main_ti = tp.get("_MainTex", base_tex_idx)
    raw_shade_ti = tp.get("_ShadeTexture")
    shade_uses_base_tex = bool(isinstance(raw_shade_ti, int) and raw_shade_ti >= 0 and raw_shade_ti == main_ti)
    shade_ti = raw_shade_ti if (isinstance(raw_shade_ti, int) and raw_shade_ti >= 0 and not shade_uses_base_tex) else None

    def _opt_ti(key):
        val = tp.get(key)
        return int(val) if isinstance(val, int) and val >= 0 else None

    sd = MTOON1_SPEC_DEFAULTS
    return {
        "enabled": True,
        "unlit": False,
        "baseColorFactor": base_lin,
        "alphaMode": alpha_mode,
        "alphaCutoff": max(0.0, min(1.0, float(fp.get("_Cutoff", 0.5)))),
        "doubleSided": double_sided,
        "emissiveFactor": em_lin,
        "emissiveStrength": em_strength,
        "shadeColorFactor": shade_lin,
        "shadeUsesBaseTexture": shade_uses_base_tex,
        "shadingShiftFactor": s1,
        "shadingShiftTextureScale": 1.0,
        "shadingToonyFactor": t1,
        "giEqualizationFactor": g1,
        "parametricRimColorFactor": rim_lin,
        "parametricRimFresnelPowerFactor": max(0.0, min(100.0, float(fp.get("_RimFresnelPower", sd["parametricRimFresnelPowerFactor"])))),
        "parametricRimLiftFactor": max(-1.0, min(1.0, float(fp.get("_RimLift", sd["parametricRimLiftFactor"])))),
        "rimLightingMixFactor": max(0.0, min(1.0, float(fp.get("_RimLightingMix", sd["rimLightingMixFactor"])))),
        "matcapFactor": list(sd["matcapFactor"]),
        "outlineWidthMode": om,
        "outlineWidthFactor": ow,
        "outlineColorFactor": ol_lin,
        "outlineLightingMixFactor": max(0.0, min(1.0, float(fp.get("_OutlineLightingMix", sd["outlineLightingMixFactor"])))),
        "transparentWithZWrite": zwrite,
        "renderQueueOffsetNumber": rq_off,
        "uvAnimationScrollXSpeedFactor": float(fp.get("_UvAnimScrollX", 0.0)),
        "uvAnimationScrollYSpeedFactor": float(fp.get("_UvAnimScrollY", 0.0)),
        "uvAnimationRotationSpeedFactor": float(fp.get("_UvAnimRotation", 0.0)),
        "textures": {
            "shade_texture": shade_ti,
            "shading_shift_texture": None,
            "matcap_texture": _opt_ti("_SphereAdd"),
            "rim_texture": _opt_ti("_RimTexture"),
            "outline_texture": _opt_ti("_OutlineWidthTexture"),
            "uv_anim_mask_texture": _opt_ti("_UvAnimMaskTexture"),
            "emissive_texture": _opt_ti("_EmissionMap"),
        },
        "vrm0_raw": {
            "_ShadeShift": fp.get("_ShadeShift"),
            "_ShadeToony": fp.get("_ShadeToony"),
            "_IndirectLightIntensity": fp.get("_IndirectLightIntensity"),
            "_OutlineWidth": fp.get("_OutlineWidth"),
            "_OutlineWidthMode": fp.get("_OutlineWidthMode"),
        },
    }


def mtoon_to_npr_params(mtoon_cfg):
    """Map canonical MToon 1.0 parameters to ``AngeloNPRStylized`` shader socket values (pure Python)."""
    import math

    m = {**DEFAULT_MTOON, **(mtoon_cfg or {})}
    shift = max(-1.0, min(1.0, float(m["shadingShiftFactor"])))
    toony = max(0.0, min(1.0, float(m["shadingToonyFactor"])))
    gi_eq = max(0.0, min(1.0, float(m["giEqualizationFactor"])))
    rim_rgb = _clamp_rgb(m["parametricRimColorFactor"], (0.0, 0.0, 0.0))
    rim_pow = max(0.0, min(100.0, float(m["parametricRimFresnelPowerFactor"])))
    rim_lift = max(-1.0, min(1.0, float(m["parametricRimLiftFactor"])))
    rim_mix = max(0.0, min(1.0, float(m["rimLightingMixFactor"])))
    return {
        "shadow_threshold": max(0.02, min(0.98, 0.5 - 0.5 * shift)),
        "shadow_softness": max(0.005, min(0.45, (1.0 - toony) * 0.45)),
        "shadow_floor": max(0.0, min(1.0, 0.35 + 0.55 * gi_eq)),
        "rim_color": (rim_rgb[0], rim_rgb[1], rim_rgb[2], 1.0),
        "rim_strength": 1.0 if max(rim_rgb) > 1e-4 else 0.0,
        "rim_threshold": max(0.05, min(0.95, 0.85 - 0.05 * min(10.0, rim_pow) - 0.35 * rim_lift)),
        "rim_softness": max(0.02, min(0.35, 0.25 / max(1.0, math.sqrt(max(0.25, rim_pow))))),
        "rim_light_gating": rim_mix,
    }
