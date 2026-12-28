# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-free pose battery definitions, progression chains, and bilateral split metadata.

Imports NO ``bpy`` and NO ``numpy`` so pure-Python schema registries and bare-Python release gates
stay dependency-free. Re-exported from ``cloth_refit_spec``.
"""

from . import read_only

# Deterministic profile-free anatomical test poses:
# Each entry maps pose_id -> (category, primary_role, ((role, axis_code, degrees), ...)).
# Anatomical axis codes are resolved in the avatar's canonical orientation frame (yaw-invariant):
#   ABDUCT    : swing limb outward/upward away from body midline (mirrored L/R)
#   ADDUCT_TO_SIDE: lower arm from its rest angle down to target degrees below horizontal
#   FLEX_FWD  : swing limb or trunk forward toward avatar front (negative = extend backward)
#   TWIST     : axial twist around avatar up axis
#   BEND_KNEE : flex lower leg backward
#   BEND_ELBOW: flex forearm forward/inward
#   SHRUG     : lift shoulder/clavicle upward
#   REACH_ACROSS: swing arm forward and across chest midline
POSE_DEFINITIONS = read_only.frozen({
    "arms_raised": (
        "UPPER",
        "upper_arm_l",
        (
            ("clavicle_l", "SHRUG", 14.0),
            ("clavicle_r", "SHRUG", 14.0),
            ("upper_arm_l", "ABDUCT", 72.0),
            ("upper_arm_r", "ABDUCT", 72.0),
        ),
    ),
    "arms_forward": (
        "UPPER",
        "upper_arm_l",
        (
            ("upper_arm_l", "FLEX_FWD", 62.0),
            ("upper_arm_r", "FLEX_FWD", 62.0),
            ("forearm_l", "BEND_ELBOW", 36.0),
            ("forearm_r", "BEND_ELBOW", 36.0),
        ),
    ),
    "torso_twist_l": (
        "TORSO",
        "chest",
        (
            ("spine", "TWIST", 20.0),
            ("chest", "TWIST", 22.0),
        ),
    ),
    "torso_twist_r": (
        "TORSO",
        "chest",
        (
            ("spine", "TWIST", -20.0),
            ("chest", "TWIST", -22.0),
        ),
    ),
    "crouch_bend": (
        "LOWER",
        "thigh_l",
        (
            ("thigh_l", "FLEX_FWD", 52.0),
            ("thigh_r", "FLEX_FWD", 52.0),
            ("shin_l", "BEND_KNEE", 64.0),
            ("shin_r", "BEND_KNEE", 64.0),
            ("spine", "FLEX_FWD", 16.0),
        ),
    ),
    "shoulder_shrug": (
        "UPPER",
        "clavicle_l",
        (
            ("clavicle_l", "SHRUG", 18.0),
            ("clavicle_r", "SHRUG", 18.0),
            ("upper_arm_l", "ABDUCT", -16.0),
            ("upper_arm_r", "ABDUCT", -16.0),
        ),
    ),
    "stride_step": (
        "LOWER",
        "thigh_l",
        (
            ("thigh_l", "FLEX_FWD", 44.0),
            ("thigh_r", "FLEX_FWD", -26.0),
            ("shin_l", "BEND_KNEE", 28.0),
            ("shin_r", "BEND_KNEE", 36.0),
        ),
    ),
    "seated_chair": (
        "LOWER",
        "thigh_l",
        (
            ("thigh_l", "FLEX_FWD", 86.0),
            ("thigh_r", "FLEX_FWD", 86.0),
            ("shin_l", "BEND_KNEE", 88.0),
            ("shin_r", "BEND_KNEE", 88.0),
            ("spine", "FLEX_FWD", 8.0),
        ),
    ),
    "deep_squat": (
        "LOWER",
        "thigh_l",
        (
            ("thigh_l", "FLEX_FWD", 104.0),
            ("thigh_r", "FLEX_FWD", 104.0),
            ("shin_l", "BEND_KNEE", 118.0),
            ("shin_r", "BEND_KNEE", 118.0),
            ("spine", "FLEX_FWD", 22.0),
        ),
    ),
    "cross_body_reach": (
        "UPPER",
        "upper_arm_l",
        (
            ("clavicle_l", "FLEX_FWD", 14.0),
            ("upper_arm_l", "REACH_ACROSS", 54.0),
            ("forearm_l", "BEND_ELBOW", 48.0),
            ("chest", "TWIST", -14.0),
        ),
    ),
    "arm_overhead": (
        "UPPER",
        "upper_arm_l",
        (
            ("clavicle_l", "SHRUG", 24.0),
            ("clavicle_r", "SHRUG", 24.0),
            ("upper_arm_l", "ABDUCT", 128.0),
            ("upper_arm_r", "ABDUCT", 128.0),
        ),
    ),
    "arms_down": (
        "UPPER",
        "upper_arm_l",
        (
            ("clavicle_l", "SHRUG", -5.0),
            ("clavicle_r", "SHRUG", -5.0),
            ("upper_arm_l", "ADDUCT_TO_SIDE", 72.0),
            ("upper_arm_r", "ADDUCT_TO_SIDE", 72.0),
        ),
    ),
    "arms_back": (
        "UPPER",
        "upper_arm_l",
        (
            ("clavicle_l", "FLEX_FWD", -10.0),
            ("clavicle_r", "FLEX_FWD", -10.0),
            ("upper_arm_l", "FLEX_FWD", -44.0),
            ("upper_arm_r", "FLEX_FWD", -44.0),
            ("forearm_l", "BEND_ELBOW", 18.0),
            ("forearm_r", "BEND_ELBOW", 18.0),
        ),
    ),
    "leg_split_l": (
        "LOWER",
        "thigh_l",
        (
            ("thigh_l", "ABDUCT", 48.0),
            ("shin_l", "BEND_KNEE", 18.0),
        ),
    ),
    "leg_split_r": (
        "LOWER",
        "thigh_r",
        (
            ("thigh_r", "ABDUCT", 48.0),
            ("shin_r", "BEND_KNEE", 18.0),
        ),
    ),
})

_FULL_ROM_POSES = (
    "arms_raised", "arms_forward", "arms_down", "arms_back",
    "torso_twist_l", "torso_twist_r",
    "crouch_bend", "shoulder_shrug", "stride_step",
    "seated_chair", "deep_squat", "cross_body_reach", "arm_overhead",
    "leg_split_l", "leg_split_r",
)

POSE_PROFILES = read_only.frozen({
    "STANDARD": ("arms_raised", "arms_forward", "torso_twist_l", "crouch_bend", "shoulder_shrug"),
    "PRE_SIM_SCREEN": ("arms_raised", "cross_body_reach", "seated_chair"),
    "UPPER_BODY": ("arms_raised", "arms_forward", "torso_twist_l", "shoulder_shrug", "cross_body_reach"),
    "LOWER_BODY": ("crouch_bend", "stride_step", "seated_chair", "deep_squat"),
    "FULL": _FULL_ROM_POSES,
    "EXTENDED": _FULL_ROM_POSES,
})

# Bilateral poses whose corrective shape keys split cleanly into unilateral L/R keys driven by each side's own bone.
BILATERAL_POSE_ROLES = read_only.frozen({
    "arms_raised": ("upper_arm_l", "upper_arm_r"),
    "arms_forward": ("upper_arm_l", "upper_arm_r"),
    "arms_down": ("upper_arm_l", "upper_arm_r"),
    "arms_back": ("upper_arm_l", "upper_arm_r"),
    "crouch_bend": ("thigh_l", "thigh_r"),
    "stride_step": ("thigh_l", "thigh_r"),
    "shoulder_shrug": ("clavicle_l", "clavicle_r"),
    "seated_chair": ("thigh_l", "thigh_r"),
    "deep_squat": ("thigh_l", "thigh_r"),
    "arm_overhead": ("upper_arm_l", "upper_arm_r"),
})

# Ordered same-axis progression families that use non-overlapping piecewise-linear hat F-Curves
# so EXTENDED/LOWER_BODY correctives never double- or quadruple-stack at extreme angles.
POSE_PROGRESSION_FAMILIES = (
    ("stride_step", "crouch_bend", "seated_chair", "deep_squat"),
    ("arms_raised", "arm_overhead"),
)

BODY_REGIONS = (
    "head", "neck", "chest", "back", "abdomen", "pelvis",
    "shoulder_l", "shoulder_r", "underarm_l", "underarm_r",
    "upper_arm_l", "upper_arm_r", "forearm_l", "forearm_r",
    "hand_l", "hand_r", "thigh_l", "thigh_r", "shin_l", "shin_r",
    "foot_l", "foot_r",
)
REGION_TO_ID = read_only.frozen({name: i for i, name in enumerate(BODY_REGIONS)})
DEFAULT_EXEMPT_REGIONS = ("head", "neck", "hand_l", "hand_r", "foot_l", "foot_r")

_S45 = 0.7071067811865476
CAMERA_DIRECTIONS = read_only.frozen({
    "FRONT": (0.0, -1.0, 0.0),
    "FRONT_RIGHT": (-_S45, -_S45, 0.0),
    "RIGHT": (-1.0, 0.0, 0.0),
    "BACK_RIGHT": (-_S45, _S45, 0.0),
    "BACK": (0.0, 1.0, 0.0),
    "BACK_LEFT": (_S45, _S45, 0.0),
    "LEFT": (1.0, 0.0, 0.0),
    "FRONT_LEFT": (_S45, -_S45, 0.0),
    "TOP_OBLIQUE": (0.0, -0.8191520442889918, 0.573576436351046),
    "LOW_UP": (0.0, -0.848048096156426, -0.5299192642332049),
})
CANONICAL_8_CAMERAS = (
    "FRONT", "FRONT_RIGHT", "RIGHT", "BACK_RIGHT",
    "BACK", "BACK_LEFT", "LEFT", "FRONT_LEFT",
)
ALL_10_CAMERAS = CANONICAL_8_CAMERAS + ("TOP_OBLIQUE", "LOW_UP")


def resolve_camera_names(cameras=8):
    """Resolve an int count, preset string, or explicit sequence into valid camera names."""
    if isinstance(cameras, (list, tuple)):
        out = tuple(str(c).upper() for c in cameras if str(c).upper() in CAMERA_DIRECTIONS)
        return out or CANONICAL_8_CAMERAS
    if isinstance(cameras, str):
        key = cameras.strip().upper()
        if key in ("ALL", "FULL", "10"):
            return ALL_10_CAMERAS
        return (key,) if key in CAMERA_DIRECTIONS else CANONICAL_8_CAMERAS
    n = int(cameras)
    if n <= 4:
        return ("FRONT", "RIGHT", "BACK", "LEFT")
    return ALL_10_CAMERAS if n >= 9 else CANONICAL_8_CAMERAS


def summarize_findings(findings):
    """Build concise human-readable summary lines for every exposed skin finding."""
    out = []
    for f in findings:
        if f["kind"] == "poke_through":
            out.append("%s [%s]: poke_through at %s (%.1f cm^2, %.2f mm)" % (
                f["pose"], f["camera"], f["region"], f["area_cm2"], f["max_depth_mm"],
            ))
        else:
            out.append("%s [%s]: open_gap at %s (%.1f cm^2)" % (
                f["pose"], f["camera"], f["region"], f["area_cm2"],
            ))
    return out
