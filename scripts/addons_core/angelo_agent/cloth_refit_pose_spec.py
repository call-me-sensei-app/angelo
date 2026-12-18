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
#   FLEX_FWD  : swing limb or trunk forward toward avatar front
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
})

POSE_PROFILES = read_only.frozen({
    "STANDARD": ("arms_raised", "arms_forward", "torso_twist_l", "crouch_bend", "shoulder_shrug"),
    "PRE_SIM_SCREEN": ("arms_raised", "cross_body_reach", "seated_chair"),
    "UPPER_BODY": ("arms_raised", "arms_forward", "torso_twist_l", "shoulder_shrug", "cross_body_reach"),
    "LOWER_BODY": ("crouch_bend", "stride_step", "seated_chair", "deep_squat"),
    "FULL": (
        "arms_raised", "arms_forward", "torso_twist_l", "torso_twist_r",
        "crouch_bend", "shoulder_shrug", "stride_step",
    ),
    "EXTENDED": (
        "arms_raised", "arms_forward", "torso_twist_l", "torso_twist_r",
        "crouch_bend", "shoulder_shrug", "stride_step",
        "seated_chair", "deep_squat", "cross_body_reach", "arm_overhead",
    ),
})

# Bilateral poses whose corrective shape keys split cleanly into unilateral L/R keys driven by each side's own bone.
BILATERAL_POSE_ROLES = read_only.frozen({
    "arms_raised": ("upper_arm_l", "upper_arm_r"),
    "arms_forward": ("upper_arm_l", "upper_arm_r"),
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
