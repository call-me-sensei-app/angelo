# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python preset tables for Angelo Reference & Fold Sandbox (NO_NUMPY_OK, zero bpy).

Contains the 16 roll-invariant anatomical hand pose presets, 12 clothing study body poses,
6 garment shortcuts, and 6 studio lighting rigs.
"""

from types import MappingProxyType


def n_(text):
    return text

GARMENT_SHORTCUTS = MappingProxyType({
    "SHIRT": MappingProxyType({
        "subject": "TOPS", "label": n_("Shirt"), "block": "COLLARED_SHIRT",
        "default_fabric": "COTTON_POPLIN", "has_buttons": True, "has_sleeves": True, "has_length": False,
    }),
    "COAT": MappingProxyType({
        "subject": "TOPS", "label": n_("Coat"), "block": "TAILORED_BLAZER",
        "default_fabric": "WOOL_GABARDINE", "has_buttons": False, "has_sleeves": True, "has_length": False,
    }),
    "HOODIE": MappingProxyType({
        "subject": "TOPS", "label": n_("Hoodie"), "block": "HOODIE",
        "default_fabric": "COTTON_FLEECE", "has_buttons": False, "has_sleeves": True, "has_length": False,
    }),
    "PLEATED_SKIRT": MappingProxyType({
        "subject": "BOTTOMS", "label": n_("Pleated"), "block": "PLEATED_SKIRT",
        "default_fabric": "PLEATED_POLY_TWILL", "has_buttons": False, "has_sleeves": False, "has_length": True,
    }),
    "LONG_SKIRT": MappingProxyType({
        "subject": "BOTTOMS", "label": n_("Long Skirt"), "block": "ALINE_SKIRT",
        "default_fabric": "WOOL_GABARDINE", "has_buttons": False, "has_sleeves": False, "has_length": True,
    }),
    "TROUSERS": MappingProxyType({
        "subject": "BOTTOMS", "label": n_("Trousers"), "block": "TAILORED_TROUSERS",
        "default_fabric": "HEAVY_DENIM", "has_buttons": False, "has_sleeves": False, "has_length": False,
    }),
})
GARMENT_KEYS = tuple(GARMENT_SHORTCUTS.keys())
TOP_GARMENT_KEYS = ("SHIRT", "COAT", "HOODIE")
BOTTOM_GARMENT_KEYS = ("PLEATED_SKIRT", "LONG_SKIRT", "TROUSERS")
FIT_EASE_MM = MappingProxyType({"SLIM": 4.0, "REGULAR": 9.0, "LOOSE": 20.0})


def _d(m, p, d, sp=0.0, tw=0.0):
    return ((float(m), float(sp), float(tw)), (float(p), 0.0, 0.0), (float(d), 0.0, 0.0))


def _t(c_f, c_s, c_t, m_f, i_f):
    return ((float(c_f), float(c_s), float(c_t)), (float(m_f), 0.0, 0.0), (float(i_f), 0.0, 0.0))


HAND_POSE_PRESETS = MappingProxyType({
    "RELAXED": MappingProxyType({
        "label": n_("Relaxed"),
        "digits": MappingProxyType({
            "thumb": _t(14, 24, 12, 12, 14), "index": _d(18, 26, 16, 4),
            "middle": _d(22, 32, 20, 0), "ring": _d(28, 38, 24, -4), "little": _d(34, 44, 28, -8),
        }),
    }),
    "OPEN": MappingProxyType({
        "label": n_("Open"),
        "digits": MappingProxyType({
            "thumb": _t(-8, 42, -8, -4, 0), "index": _d(-8, 16, 2, 14),
            "middle": _d(-6, 0, 0, 2), "ring": _d(-6, 0, 0, -6), "little": _d(-8, 2, 0, -18),
        }),
    }),
    "FLAT": MappingProxyType({
        "label": n_("Flat"),
        "digits": MappingProxyType({
            "thumb": _t(0, 12, 0, 0, 0), "index": _d(0, 0, 0, 0),
            "middle": _d(0, 0, 0, 0), "ring": _d(0, 0, 0, 0), "little": _d(0, 0, 0, 0),
        }),
    }),
    "FIST": MappingProxyType({
        "label": n_("Fist"),
        "digits": MappingProxyType({
            "thumb": _t(40, 32, 28, 36, 42), "index": _d(86, 102, 72, -3),
            "middle": _d(88, 104, 74, 0), "ring": _d(90, 104, 74, 3), "little": _d(92, 104, 74, 6),
        }),
    }),
    "POINT": MappingProxyType({
        "label": n_("Point"),
        "digits": MappingProxyType({
            "thumb": _t(30, 48, 20, 28, 30), "index": _d(-4, 2, 0, 4),
            "middle": _d(82, 95, 64, 0), "ring": _d(86, 98, 66, 4), "little": _d(88, 98, 68, 8),
        }),
    }),
    "VICTORY": MappingProxyType({
        "label": n_("Victory"),
        "digits": MappingProxyType({
            "thumb": _t(34, 52, 22, 34, 42), "index": _d(-4, 2, 0, 14),
            "middle": _d(-4, 2, 0, -10), "ring": _d(84, 98, 68, 4), "little": _d(88, 100, 70, 8),
        }),
    }),
    "OK": MappingProxyType({
        "label": n_("OK"),
        "digits": MappingProxyType({
            "thumb": _t(34, 56, 24, 34, 44), "index": _d(52, 68, 52, -6),
            "middle": _d(6, 10, 6, 4), "ring": _d(10, 14, 8, -4), "little": _d(14, 18, 10, -10),
        }),
    }),
    "LIKE": MappingProxyType({
        "label": n_("Like"),
        "digits": MappingProxyType({
            "thumb": _t(-14, 42, -10, -6, 0), "index": _d(82, 96, 68, -4),
            "middle": _d(84, 98, 70, 0), "ring": _d(86, 100, 72, 4), "little": _d(88, 100, 72, 8),
        }),
    }),
    "ROCK": MappingProxyType({
        "label": n_("Rock"),
        "digits": MappingProxyType({
            "thumb": _t(26, 44, 16, 26, 30), "index": _d(-6, 4, 2, 10),
            "middle": _d(84, 98, 68, 0), "ring": _d(86, 100, 70, 4), "little": _d(-6, 4, 2, -14),
        }),
    }),
    "GUN": MappingProxyType({
        "label": n_("Gun"),
        "digits": MappingProxyType({
            "thumb": _t(-14, 46, -8, -4, 0), "index": _d(-2, 2, 0, 4),
            "middle": _d(-2, 2, 0, -2), "ring": _d(84, 96, 66, 4), "little": _d(88, 98, 68, 8),
        }),
    }),
    "CALL_ME": MappingProxyType({
        "label": n_("Call Me"),
        "digits": MappingProxyType({
            "thumb": _t(-12, 50, -10, -6, 0), "index": _d(84, 96, 68, -2),
            "middle": _d(86, 98, 70, 0), "ring": _d(88, 98, 70, 4), "little": _d(-8, 6, 4, -18),
        }),
    }),
    "PINCH": MappingProxyType({
        "label": n_("Pinch"),
        "digits": MappingProxyType({
            "thumb": _t(30, 52, 22, 26, 28), "index": _d(44, 52, 34, -4),
            "middle": _d(28, 36, 22, -2), "ring": _d(34, 44, 28, -4), "little": _d(40, 50, 32, -8),
        }),
    }),
    "CLAW": MappingProxyType({
        "label": n_("Claw"),
        "digits": MappingProxyType({
            "thumb": _t(18, 42, 14, 34, 52), "index": _d(22, 68, 56, 10),
            "middle": _d(24, 72, 58, 0), "ring": _d(26, 72, 58, -6), "little": _d(28, 70, 56, -14),
        }),
    }),
    "CUP_GRIP": MappingProxyType({
        "label": n_("Cup Grip"),
        "digits": MappingProxyType({
            "thumb": _t(8, 30, 14, 16, 22), "index": _d(36, 44, 26, 2),
            "middle": _d(38, 46, 28, 0), "ring": _d(40, 48, 30, -1), "little": _d(42, 50, 32, -3),
        }),
    }),
    "PEN_GRIP": MappingProxyType({
        "label": n_("Pen Grip"),
        "digits": MappingProxyType({
            "thumb": _t(32, 50, 20, 24, 20), "index": _d(54, 58, 28, -6),
            "middle": _d(58, 64, 36, -2), "ring": _d(68, 76, 52, 2), "little": _d(74, 82, 58, 6),
        }),
    }),
    "BLADE": MappingProxyType({
        "label": n_("Blade"),
        "digits": MappingProxyType({
            "thumb": _t(18, 26, 10, 14, 10), "index": _d(2, 2, 0, -4),
            "middle": _d(2, 2, 0, 0), "ring": _d(2, 2, 0, 4), "little": _d(2, 2, 0, 6),
        }),
    }),
})
HAND_POSE_KEYS = tuple(HAND_POSE_PRESETS.keys())
HAND_POSE_CHOICES = tuple((k, v["label"]) for k, v in HAND_POSE_PRESETS.items())

BODY_POSE_PRESETS = MappingProxyType({
    "STAND": MappingProxyType({"subject": "BOTH", "label": n_("Stand"), "rotations": ()}),
    "HANDS_ON_HIPS": MappingProxyType({
        "subject": "TOPS", "label": n_("Hands on Hips"),
        "rotations": (
            ("upper_arm_l", "ABDUCT", 18.0), ("upper_arm_r", "ABDUCT", 18.0),
            ("forearm_l", "ABDUCT", -64.0), ("forearm_r", "ABDUCT", -64.0),
            ("forearm_l", "FLEX_FWD", 8.0), ("forearm_r", "FLEX_FWD", 8.0),
            ("chest", "FLEX_FWD", -3.0),
        ),
    }),
    "HOLDING": MappingProxyType({
        "subject": "TOPS", "label": n_("Holding"),
        "rotations": (
            ("upper_arm_l", "FLEX_FWD", 32.0), ("upper_arm_r", "FLEX_FWD", 32.0),
            ("forearm_l", "BEND_ELBOW", 82.0), ("forearm_r", "BEND_ELBOW", 82.0),
        ),
    }),
    "REACH": MappingProxyType({
        "subject": "TOPS", "label": n_("Reach"),
        "rotations": (
            ("clavicle_r", "FLEX_FWD", 12.0), ("upper_arm_r", "FLEX_FWD", 82.0),
            ("forearm_r", "BEND_ELBOW", 12.0), ("upper_arm_l", "ABDUCT", 14.0),
            ("forearm_l", "BEND_ELBOW", 28.0), ("chest", "TWIST", 16.0),
        ),
    }),
    "ARM_UP": MappingProxyType({
        "subject": "TOPS", "label": n_("Arm Up"),
        "rotations": (
            ("clavicle_r", "SHRUG", 20.0), ("upper_arm_r", "ABDUCT", 132.0),
            ("forearm_r", "BEND_ELBOW", 16.0), ("upper_arm_l", "ABDUCT", 10.0),
        ),
    }),
    "TWIST": MappingProxyType({
        "subject": "TOPS", "label": n_("Twist"),
        "rotations": (
            ("spine", "TWIST", 18.0), ("chest", "TWIST", 26.0),
            ("upper_arm_l", "FLEX_FWD", 26.0), ("forearm_l", "BEND_ELBOW", 42.0),
            ("upper_arm_r", "ABDUCT", 24.0), ("forearm_r", "BEND_ELBOW", 30.0),
        ),
    }),
    "SIDE_SIT": MappingProxyType({
        "subject": "BOTTOMS", "label": n_("Side Sit"),
        "rotations": (
            ("thigh_l", "FLEX_FWD", 74.0), ("shin_l", "BEND_KNEE", 108.0),
            ("thigh_r", "FLEX_FWD", 58.0), ("thigh_r", "ABDUCT", 26.0), ("shin_r", "BEND_KNEE", 118.0),
            ("spine", "TWIST", -14.0),
        ),
    }),
    "KNEES_TOGETHER": MappingProxyType({
        "subject": "BOTTOMS", "label": n_("Knees Together"),
        "rotations": (
            ("thigh_l", "FLEX_FWD", 86.0), ("thigh_r", "FLEX_FWD", 86.0),
            ("shin_l", "BEND_KNEE", 88.0), ("shin_r", "BEND_KNEE", 88.0),
            ("spine", "FLEX_FWD", 6.0),
        ),
    }),
    "SQUAT": MappingProxyType({
        "subject": "BOTTOMS", "label": n_("Squat"),
        "rotations": (
            ("thigh_l", "FLEX_FWD", 106.0), ("thigh_r", "FLEX_FWD", 106.0),
            ("shin_l", "BEND_KNEE", 122.0), ("shin_r", "BEND_KNEE", 122.0),
            ("spine", "FLEX_FWD", 20.0),
        ),
    }),
    "W_SIT": MappingProxyType({
        "subject": "BOTTOMS", "label": n_("W-Sit"),
        "rotations": (
            ("thigh_l", "FLEX_FWD", 82.0), ("thigh_l", "ABDUCT", 24.0), ("shin_l", "BEND_KNEE", 126.0),
            ("thigh_r", "FLEX_FWD", 82.0), ("thigh_r", "ABDUCT", 24.0), ("shin_r", "BEND_KNEE", 126.0),
            ("spine", "FLEX_FWD", 8.0),
        ),
    }),
    "SEIZA": MappingProxyType({
        "subject": "BOTTOMS", "label": n_("Seiza"),
        "rotations": (
            ("thigh_l", "FLEX_FWD", 88.0), ("thigh_r", "FLEX_FWD", 88.0),
            ("shin_l", "BEND_KNEE", 136.0), ("shin_r", "BEND_KNEE", 136.0),
        ),
    }),
})
BODY_POSE_KEYS = tuple(BODY_POSE_PRESETS.keys())
TOP_POSE_KEYS = ("STAND", "HANDS_ON_HIPS", "HOLDING", "REACH", "ARM_UP", "TWIST")
BOTTOM_POSE_KEYS = ("STAND", "SIDE_SIT", "KNEES_TOGETHER", "SQUAT", "W_SIT", "SEIZA")
TOP_POSE_CHOICES = tuple((k, BODY_POSE_PRESETS[k]["label"]) for k in TOP_POSE_KEYS)
BOTTOM_POSE_CHOICES = tuple((k, BODY_POSE_PRESETS[k]["label"]) for k in BOTTOM_POSE_KEYS)

LIGHT_PRESET_RIGS = MappingProxyType({
    "REMBRANDT": (42.0, 36.0, 220.0, 48.0, 75.0),
    "SIDE": (86.0, 14.0, 240.0, 32.0, 55.0),
    "FRONT": (8.0, 22.0, 200.0, 70.0, 40.0),
    "TOP": (12.0, 82.0, 230.0, 36.0, 45.0),
    "UNDER": (14.0, -34.0, 200.0, 30.0, 50.0),
    "BACKLIGHT": (168.0, 28.0, 280.0, 42.0, 110.0),
})
