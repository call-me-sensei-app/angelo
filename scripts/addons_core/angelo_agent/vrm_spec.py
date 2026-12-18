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
VRM1_TO_VRM0_COMMERCIAL = {
    "personalNonProfit": "Disallow",
    "personalProfit": "Allow",
    "corporation": "Allow",
}

FIRST_PERSON_TYPES_VRM1 = ("auto", "both", "thirdPersonOnly", "firstPersonOnly")
FIRST_PERSON_TO_VRM0 = {
    "auto": "Auto",
    "both": "Both",
    "thirdPersonOnly": "ThirdPersonOnly",
    "firstPersonOnly": "FirstPersonOnly",
}

LOOKAT_TYPES_VRM1 = ("bone", "expression")
LOOKAT_TO_VRM0 = {"bone": "Bone", "expression": "BlendShape"}

MTOON_OUTLINE_MODES = ("none", "worldCoordinates", "screenCoordinates")
MTOON_OUTLINE_TO_VRM0_INT = {"none": 0.0, "worldCoordinates": 1.0, "screenCoordinates": 2.0}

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
