# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema, 18 physical support tables, shot framing & 7 cinema lens kits for ``cine_camera_ops`` (NO_NUMPY_OK)."""

from __future__ import annotations

from ...action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

CINE_SHOT_PROP = "angelo_cine_shot_v1"
CINE_RIG_PROP = "angelo_cine_rig_v1"
CINE_ORIG_PROP = "angelo_cine_orig_v1"
CINE_LENS_PROP = "angelo_cine_lens_v1"
CINE_AUDIT_PROP = "angelo_cine_audit_v1"
CINE_FOOTSTEPS_PROP = "angelo_cine_footsteps_v1"
CINE_PROXY_PROP = "angelo_cine_proxy_v1"

CINE_CAMERA_OPS = (
    "INSPECT",
    "LIST_CATALOG",
    "COMPILE_SHOT",
    "AUDIT_CAMERA",
    "AUTO_FIX",
    "APPLY_LENS_KIT",
    "EXPORT_FOOTSTEPS",
    "SPAWN_GEAR_PROXY",
    "REMOVE_GEAR_PROXY",
    "BAKE_SHOT",
    "REMOVE_SHOT",
    "AUDIT_STORYBOARD",
)

CAMERA_SUPPORTS = (
    "LOCK",
    "HEAD",
    "SLIDER",
    "DOLLY",
    "PEDESTAL",
    "JIB",
    "CRANE",
    "SHOULDER",
    "HIP",
    "STABILIZER",
    "LOW_STABILIZER",
    "TRINITY",
    "GIMBAL",
    "VEHICLE",
    "ARM_CAR",
    "DRONE",
    "FPV",
    "VIRTUAL",
)

FRAMING_SIZES = (
    "EXTREME_CLOSE_UP",
    "CLOSE_UP",
    "MEDIUM_CLOSE_UP",
    "MEDIUM",
    "MEDIUM_WIDE",
    "FULL",
    "WIDE",
    "OVER_SHOULDER",
    "ECU",
    "CU",
    "MCU",
    "MS",
    "MWS",
    "FS",
    "WS",
    "OTS",
)

FRAMING_ALIASES = {
    "ECU": "EXTREME_CLOSE_UP",
    "CU": "CLOSE_UP",
    "MCU": "MEDIUM_CLOSE_UP",
    "MS": "MEDIUM",
    "MWS": "MEDIUM_WIDE",
    "FS": "FULL",
    "WS": "WIDE",
    "OTS": "OVER_SHOULDER",
}

FRAMING_PROFILES = {
    "EXTREME_CLOSE_UP": {"label": "Extreme Close-Up (ECU)", "frame_height_ratio": 0.16, "aim_z_ratio": 0.88, "azimuth_deg": 12.0},
    "CLOSE_UP": {"label": "Close-Up (CU)", "frame_height_ratio": 0.28, "aim_z_ratio": 0.84, "azimuth_deg": 18.0},
    "MEDIUM_CLOSE_UP": {"label": "Medium Close-Up (MCU)", "frame_height_ratio": 0.42, "aim_z_ratio": 0.78, "azimuth_deg": 20.0},
    "MEDIUM": {"label": "Medium Shot (MS)", "frame_height_ratio": 0.64, "aim_z_ratio": 0.68, "azimuth_deg": 22.0},
    "MEDIUM_WIDE": {"label": "Medium Wide (MWS)", "frame_height_ratio": 0.92, "aim_z_ratio": 0.56, "azimuth_deg": 25.0},
    "FULL": {"label": "Full Body (FS)", "frame_height_ratio": 1.24, "aim_z_ratio": 0.50, "azimuth_deg": 25.0},
    "WIDE": {"label": "Wide Establishing (WS)", "frame_height_ratio": 2.20, "aim_z_ratio": 0.50, "azimuth_deg": 30.0},
    "OVER_SHOULDER": {"label": "Over-The-Shoulder (OTS)", "frame_height_ratio": 0.50, "aim_z_ratio": 0.80, "azimuth_deg": 32.0},
}

OPERATOR_MANNERS = ("STEADY", "LOOSE")
FOLLOW_MODES = ("NONE", "FOLLOW", "TRAIL")
WHIP_KINDS = ("WHIP", "PAN")

LENS_KIT_IDS = (
    "CLASSIC_S35",
    "FAST_PRIME_S35",
    "VINTAGE_FF",
    "LARGE_FORMAT",
    "ANAMORPHIC_2X",
    "SUPER_16",
    "CINE_ZOOM",
)

SHOT_PRESET_IDS = (
    "STREET_HANDOFF",
    "SHOULDER_FOLLOW",
    "WHIP_REVEAL",
    "CRANE_RISER",
    "FPV_CHASE",
    "STEADICAM_ORBIT",
    "DOLLY_PUSH",
    "LOW_CHASE_STABILIZER",
    "TRINITY_STAIR_TRANSITION",
    "ARM_CAR_PURSUIT",
)

# Physical kinematic limits + mechanical compliance for all 18 camera supports.
# Calibrated to real production camera rigs (SI units: m/s, m/s^2, m/s^3, deg/s, kg, Hz).
SUPPORT_PROFILES = {
    "LOCK": {
        "category": "STATIC",
        "label": "Locked Tripod",
        "stands_still": True,
        "head_late_s": 0.0,
        "usual_mass_kg": 6.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 0.02, "travel_accel": 0.08, "travel_jolt": 0.6, "corner": 0.05,
            "turn_speed": 0.8, "turn_accel": 4.0, "turn_jolt": 30.0,
            "whip_speed": 1.0, "whip_accel": 5.0, "whip_jolt": 35.0,
        },
        "give": {
            "flex": 0.0, "drag": 0.0, "behind_s": 0.0, "nod": 0.0, "lean": 0.0,
            "hz": 12.0, "damping": 0.95, "rumble_hz": 0.0, "rumble_pos": 0.0, "rumble_rot": 0.0,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.0, "isolation_hz": 0.0, "banks": False,
        },
    },
    "HEAD": {
        "category": "STATIC",
        "label": "Fluid / Geared Head",
        "stands_still": True,
        "head_late_s": 0.12,
        "usual_mass_kg": 7.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 0.04, "travel_accel": 0.12, "travel_jolt": 1.0, "corner": 0.1,
            "turn_speed": 75.0, "turn_accel": 140.0, "turn_jolt": 900.0,
            "whip_speed": 340.0, "whip_accel": 1350.0, "whip_jolt": 11000.0,
        },
        "give": {
            "flex": 0.002, "drag": 0.015, "behind_s": 0.06, "nod": 0.0, "lean": 0.0,
            "hz": 8.5, "damping": 0.92, "rumble_hz": 0.0, "rumble_pos": 0.0, "rumble_rot": 0.0,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.04, "isolation_hz": 0.0, "banks": False,
        },
    },
    "SLIDER": {
        "category": "MOUNTED",
        "label": "Precision Slider",
        "stands_still": False,
        "head_late_s": 0.15,
        "usual_mass_kg": 5.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 1.4, "travel_accel": 2.2, "travel_jolt": 12.0, "corner": 1.2,
            "turn_speed": 65.0, "turn_accel": 125.0, "turn_jolt": 800.0,
            "whip_speed": 260.0, "whip_accel": 1000.0, "whip_jolt": 8500.0,
        },
        "give": {
            "flex": 0.004, "drag": 0.02, "behind_s": 0.07, "nod": 0.08, "lean": 0.04,
            "hz": 7.5, "damping": 0.88, "rumble_hz": 14.0, "rumble_pos": 0.0005, "rumble_rot": 0.015,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.05, "isolation_hz": 0.0, "banks": False,
        },
    },
    "DOLLY": {
        "category": "MOUNTED",
        "label": "Studio Dolly on Rails",
        "stands_still": False,
        "head_late_s": 0.18,
        "usual_mass_kg": 18.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 3.4, "travel_accel": 2.6, "travel_jolt": 11.0, "corner": 2.4,
            "turn_speed": 75.0, "turn_accel": 140.0, "turn_jolt": 850.0,
            "whip_speed": 300.0, "whip_accel": 1200.0, "whip_jolt": 9500.0,
        },
        "give": {
            "flex": 0.009, "drag": 0.035, "behind_s": 0.12, "nod": 0.16, "lean": 0.12,
            "hz": 4.8, "damping": 0.82, "rumble_hz": 6.0, "rumble_pos": 0.00045, "rumble_rot": 0.02,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.04, "isolation_hz": 0.0, "banks": False,
        },
    },
    "PEDESTAL": {
        "category": "MOUNTED",
        "label": "Hydraulic Pedestal",
        "stands_still": False,
        "head_late_s": 0.15,
        "usual_mass_kg": 16.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 2.0, "travel_accel": 1.8, "travel_jolt": 8.0, "corner": 1.6,
            "turn_speed": 60.0, "turn_accel": 110.0, "turn_jolt": 700.0,
            "whip_speed": 240.0, "whip_accel": 950.0, "whip_jolt": 8000.0,
        },
        "give": {
            "flex": 0.006, "drag": 0.025, "behind_s": 0.10, "nod": 0.10, "lean": 0.08,
            "hz": 5.5, "damping": 0.88, "rumble_hz": 7.0, "rumble_pos": 0.0007, "rumble_rot": 0.02,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.04, "isolation_hz": 0.0, "banks": False,
        },
    },
    "JIB": {
        "category": "MOUNTED",
        "label": "Counterweighted Jib Arm",
        "stands_still": False,
        "head_late_s": 0.30,
        "usual_mass_kg": 12.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 4.2, "travel_accel": 3.4, "travel_jolt": 14.0, "corner": 3.2,
            "turn_speed": 80.0, "turn_accel": 150.0, "turn_jolt": 950.0,
            "whip_speed": 290.0, "whip_accel": 1150.0, "whip_jolt": 9200.0,
        },
        "give": {
            "flex": 0.018, "drag": 0.055, "behind_s": 0.18, "nod": 0.24, "lean": 0.18,
            "hz": 3.1, "damping": 0.72, "rumble_hz": 5.2, "rumble_pos": 0.0018, "rumble_rot": 0.045,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.08, "isolation_hz": 0.0, "banks": False,
        },
    },
    "CRANE": {
        "category": "MOUNTED",
        "label": "Technocrane / Boom",
        "stands_still": False,
        "head_late_s": 0.30,
        "usual_mass_kg": 24.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 7.5, "travel_accel": 5.0, "travel_jolt": 18.0, "corner": 4.8,
            "turn_speed": 85.0, "turn_accel": 165.0, "turn_jolt": 1000.0,
            "whip_speed": 310.0, "whip_accel": 1250.0, "whip_jolt": 10000.0,
        },
        "give": {
            "flex": 0.028, "drag": 0.085, "behind_s": 0.24, "nod": 0.30, "lean": 0.24,
            "hz": 2.2, "damping": 0.68, "rumble_hz": 4.0, "rumble_pos": 0.0028, "rumble_rot": 0.06,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.08, "isolation_hz": 0.0, "banks": False,
        },
    },
    "SHOULDER": {
        "category": "CARRIED",
        "label": "Shoulder Rig (Handheld)",
        "stands_still": False,
        "head_late_s": 0.15,
        "usual_mass_kg": 5.5,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 5.2, "travel_accel": 5.0, "travel_jolt": 24.0, "corner": 5.5,
            "turn_speed": 140.0, "turn_accel": 320.0, "turn_jolt": 2400.0,
            "whip_speed": 420.0, "whip_accel": 1900.0, "whip_jolt": 16000.0,
        },
        "give": {
            "flex": 0.018, "drag": 0.065, "behind_s": 0.14, "nod": 0.55, "lean": 0.65,
            "hz": 3.8, "damping": 0.62, "rumble_hz": 0.0, "rumble_pos": 0.0, "rumble_rot": 0.0,
            "step_scale": 1.0, "breath_scale": 1.0, "tremor_scale": 1.0, "isolation_hz": 0.0, "banks": False,
        },
    },
    "HIP": {
        "category": "CARRIED",
        "label": "Hip / Low-Mode Handheld",
        "stands_still": False,
        "head_late_s": 0.15,
        "usual_mass_kg": 4.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 5.6, "travel_accel": 5.4, "travel_jolt": 28.0, "corner": 6.0,
            "turn_speed": 155.0, "turn_accel": 350.0, "turn_jolt": 2700.0,
            "whip_speed": 450.0, "whip_accel": 2100.0, "whip_jolt": 18000.0,
        },
        "give": {
            "flex": 0.024, "drag": 0.08, "behind_s": 0.16, "nod": 0.72, "lean": 0.85,
            "hz": 3.3, "damping": 0.56, "rumble_hz": 0.0, "rumble_pos": 0.0, "rumble_rot": 0.0,
            "step_scale": 1.28, "breath_scale": 1.15, "tremor_scale": 1.25, "isolation_hz": 0.0, "banks": False,
        },
    },
    "STABILIZER": {
        "category": "FLOATING",
        "label": "Steadicam / Vested Stabilizer",
        "stands_still": False,
        "head_late_s": 0.20,
        "usual_mass_kg": 14.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 5.4, "travel_accel": 4.2, "travel_jolt": 18.0, "corner": 4.5,
            "turn_speed": 105.0, "turn_accel": 210.0, "turn_jolt": 1400.0,
            "whip_speed": 320.0, "whip_accel": 1300.0, "whip_jolt": 11000.0,
        },
        "give": {
            "flex": 0.016, "drag": 0.06, "behind_s": 0.22, "nod": 0.26, "lean": 0.32,
            "hz": 2.4, "damping": 0.76, "rumble_hz": 0.0, "rumble_pos": 0.0, "rumble_rot": 0.0,
            "step_scale": 0.28, "breath_scale": 0.22, "tremor_scale": 0.12, "isolation_hz": 2.2, "banks": False,
            "kerb_smooth": False,
        },
    },
    "LOW_STABILIZER": {
        "category": "FLOATING",
        "label": "Low-Mode Underslung Stabilizer",
        "stands_still": False,
        "head_late_s": 0.22,
        "usual_mass_kg": 14.5,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 4.8, "travel_accel": 3.8, "travel_jolt": 16.0, "corner": 4.2,
            "turn_speed": 98.0, "turn_accel": 195.0, "turn_jolt": 1300.0,
            "whip_speed": 300.0, "whip_accel": 1200.0, "whip_jolt": 10000.0,
        },
        "give": {
            "flex": 0.019, "drag": 0.068, "behind_s": 0.24, "nod": 0.28, "lean": 0.36,
            "hz": 2.1, "damping": 0.78, "rumble_hz": 0.0, "rumble_pos": 0.0, "rumble_rot": 0.0,
            "step_scale": 0.24, "breath_scale": 0.20, "tremor_scale": 0.10, "isolation_hz": 1.8, "banks": False,
            "kerb_smooth": True,
        },
    },
    "TRINITY": {
        "category": "FLOATING",
        "label": "Hybrid Gimbal-Arm Stabilizer (Trinity)",
        "stands_still": False,
        "head_late_s": 0.20,
        "usual_mass_kg": 16.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 5.5, "travel_accel": 4.5, "travel_jolt": 19.0, "corner": 4.8,
            "turn_speed": 115.0, "turn_accel": 230.0, "turn_jolt": 1500.0,
            "whip_speed": 330.0, "whip_accel": 1350.0, "whip_jolt": 11500.0,
        },
        "give": {
            "flex": 0.013, "drag": 0.05, "behind_s": 0.20, "nod": 0.16, "lean": 0.20,
            "hz": 2.6, "damping": 0.84, "rumble_hz": 0.0, "rumble_pos": 0.0, "rumble_rot": 0.0,
            "step_scale": 0.18, "breath_scale": 0.14, "tremor_scale": 0.07, "isolation_hz": 1.6, "banks": False,
            "kerb_smooth": True,
        },
    },
    "GIMBAL": {
        "category": "FLOATING",
        "label": "3-Axis Motorized Gimbal",
        "stands_still": False,
        "head_late_s": 0.18,
        "usual_mass_kg": 3.5,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 5.8, "travel_accel": 4.8, "travel_jolt": 20.0, "corner": 5.0,
            "turn_speed": 115.0, "turn_accel": 230.0, "turn_jolt": 1500.0,
            "whip_speed": 330.0, "whip_accel": 1350.0, "whip_jolt": 11500.0,
        },
        "give": {
            "flex": 0.012, "drag": 0.045, "behind_s": 0.16, "nod": 0.14, "lean": 0.18,
            "hz": 3.2, "damping": 0.84, "rumble_hz": 0.0, "rumble_pos": 0.0, "rumble_rot": 0.0,
            "step_scale": 0.36, "breath_scale": 0.15, "tremor_scale": 0.08, "isolation_hz": 2.2, "banks": False,
        },
    },
    "VEHICLE": {
        "category": "VEHICLE",
        "label": "Tracking Vehicle / Hood Mount",
        "stands_still": False,
        "head_late_s": 0.12,
        "usual_mass_kg": 10.0,
        "mass_cap": 1.5,
        "limits": {
            "travel_speed": 36.0, "travel_accel": 11.0, "travel_jolt": 35.0, "corner": 10.5,
            "turn_speed": 95.0, "turn_accel": 190.0, "turn_jolt": 1200.0,
            "whip_speed": 340.0, "whip_accel": 1400.0, "whip_jolt": 12000.0,
        },
        "give": {
            "flex": 0.014, "drag": 0.04, "behind_s": 0.10, "nod": 0.42, "lean": 0.52,
            "hz": 4.5, "damping": 0.58, "rumble_hz": 12.5, "rumble_pos": 0.0085, "rumble_rot": 0.28,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.18, "isolation_hz": 0.0, "banks": False,
        },
    },
    "ARM_CAR": {
        "category": "VEHICLE",
        "label": "Gyro-Stabilized Camera Car (Arm Car)",
        "stands_still": False,
        "head_late_s": 0.24,
        "usual_mass_kg": 28.0,
        "mass_cap": 1.5,
        "limits": {
            "travel_speed": 38.0, "travel_accel": 10.5, "travel_jolt": 30.0, "corner": 10.0,
            "turn_speed": 90.0, "turn_accel": 175.0, "turn_jolt": 1100.0,
            "whip_speed": 310.0, "whip_accel": 1250.0, "whip_jolt": 10500.0,
        },
        "give": {
            "flex": 0.024, "drag": 0.075, "behind_s": 0.22, "nod": 0.22, "lean": 0.26,
            "hz": 1.9, "damping": 0.78, "rumble_hz": 9.5, "rumble_pos": 0.0032, "rumble_rot": 0.075,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.06, "isolation_hz": 0.0, "banks": False,
        },
    },
    "DRONE": {
        "category": "AERIAL",
        "label": "Cinema Aerial Drone",
        "stands_still": False,
        "head_late_s": 0.22,
        "usual_mass_kg": 6.0,
        "mass_cap": 1.5,
        "limits": {
            "travel_speed": 18.0, "travel_accel": 9.0, "travel_jolt": 28.0, "corner": 9.0,
            "turn_speed": 95.0, "turn_accel": 180.0, "turn_jolt": 1150.0,
            "whip_speed": 260.0, "whip_accel": 1050.0, "whip_jolt": 9000.0,
        },
        "give": {
            "flex": 0.025, "drag": 0.08, "behind_s": 0.22, "nod": 0.22, "lean": 0.28,
            "hz": 2.0, "damping": 0.78, "rumble_hz": 16.0, "rumble_pos": 0.0012, "rumble_rot": 0.04,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.10, "isolation_hz": 0.0, "banks": False,
        },
    },
    "FPV": {
        "category": "AERIAL",
        "label": "FPV Acro Drone (Banking)",
        "stands_still": False,
        "head_late_s": 0.08,
        "usual_mass_kg": 1.2,
        "mass_cap": 1.5,
        "limits": {
            "travel_speed": 34.0, "travel_accel": 26.0, "travel_jolt": 90.0, "corner": 24.0,
            "turn_speed": 260.0, "turn_accel": 720.0, "turn_jolt": 6000.0,
            "whip_speed": 520.0, "whip_accel": 2500.0, "whip_jolt": 22000.0,
        },
        "give": {
            "flex": 0.015, "drag": 0.045, "behind_s": 0.08, "nod": 0.45, "lean": 0.30,
            "hz": 5.0, "damping": 0.72, "rumble_hz": 22.0, "rumble_pos": 0.0022, "rumble_rot": 0.11,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.20, "isolation_hz": 0.0, "banks": True,
        },
    },
    "VIRTUAL": {
        "category": "VIRTUAL",
        "label": "Virtual / Reference Camera",
        "stands_still": False,
        "head_late_s": 0.0,
        "usual_mass_kg": 5.0,
        "mass_cap": 6.0,
        "limits": {
            "travel_speed": 60.0, "travel_accel": 50.0, "travel_jolt": 200.0, "corner": 45.0,
            "turn_speed": 360.0, "turn_accel": 1200.0, "turn_jolt": 10000.0,
            "whip_speed": 720.0, "whip_accel": 4000.0, "whip_jolt": 36000.0,
        },
        "give": {
            "flex": 0.0, "drag": 0.0, "behind_s": 0.0, "nod": 0.0, "lean": 0.0,
            "hz": 12.0, "damping": 1.0, "rumble_hz": 0.0, "rumble_pos": 0.0, "rumble_rot": 0.0,
            "step_scale": 0.0, "breath_scale": 0.0, "tremor_scale": 0.0, "isolation_hz": 0.0, "banks": False,
        },
    },
}

# 7 Cinema Lens Kits named strictly by optical class & gate format (matching look_spec.py policy).
LENS_KITS = {
    "CLASSIC_S35": {
        "label": "Classic Super 35 Primes (T2.0)",
        "gate_width_mm": 24.89,
        "gate_height_mm": 13.99,
        "is_zoom": False,
        "focals_mm": (18.0, 25.0, 32.0, 40.0, 50.0, 75.0, 100.0),
        "default_focal_mm": 32.0,
        "min_t_stop": 2.0,
        "blades": 8,
        "squeeze": 1.0,
        "breathing": 0.08,
        "look_preset": "CLEAN",
    },
    "FAST_PRIME_S35": {
        "label": "High-Speed Super 35 Primes (T1.3)",
        "gate_width_mm": 24.89,
        "gate_height_mm": 13.99,
        "is_zoom": False,
        "focals_mm": (18.0, 25.0, 35.0, 50.0, 65.0, 85.0),
        "default_focal_mm": 35.0,
        "min_t_stop": 1.3,
        "blades": 7,
        "squeeze": 1.0,
        "breathing": 0.14,
        "look_preset": "VINTAGE",
    },
    "VINTAGE_FF": {
        "label": "Vintage Full-Frame Primes (T1.3–T1.5)",
        "gate_width_mm": 36.0,
        "gate_height_mm": 20.25,
        "is_zoom": False,
        "focals_mm": (18.0, 24.0, 35.0, 55.0, 85.0),
        "default_focal_mm": 35.0,
        "min_t_stop": 1.3,
        "wide_min_t_stop": 1.5,
        "wide_cutoff_mm": 30.0,
        "blades": 15,
        "squeeze": 1.0,
        "breathing": 0.18,
        "look_preset": "VINTAGE",
    },
    "LARGE_FORMAT": {
        "label": "Large-Format Cine Primes (T1.8)",
        "gate_width_mm": 36.7,
        "gate_height_mm": 25.54,
        "is_zoom": False,
        "focals_mm": (18.0, 25.0, 35.0, 47.0, 75.0, 125.0),
        "default_focal_mm": 47.0,
        "min_t_stop": 1.8,
        "blades": 11,
        "squeeze": 1.0,
        "breathing": 0.05,
        "look_preset": "CLEAN",
    },
    "ANAMORPHIC_2X": {
        "label": "2x Anamorphic Scope Primes (T2.3)",
        "gate_width_mm": 43.9,
        "gate_height_mm": 18.6,
        "is_zoom": False,
        "focals_mm": (32.0, 40.0, 50.0, 75.0, 100.0, 135.0),
        "default_focal_mm": 50.0,
        "min_t_stop": 2.3,
        "blades": 11,
        "squeeze": 2.0,
        "breathing": 0.12,
        "look_preset": "ANAMORPHIC",
    },
    "SUPER_16": {
        "label": "Super 16 Documentary Primes (T1.3)",
        "gate_width_mm": 12.52,
        "gate_height_mm": 7.41,
        "is_zoom": False,
        "focals_mm": (9.5, 12.0, 16.0, 25.0, 50.0),
        "default_focal_mm": 16.0,
        "min_t_stop": 1.3,
        "blades": 9,
        "squeeze": 1.0,
        "breathing": 0.16,
        "look_preset": "DOCUMENTARY",
    },
    "CINE_ZOOM": {
        "label": "Super 35 Cinema Zoom (24–290 mm T2.8)",
        "gate_width_mm": 24.89,
        "gate_height_mm": 13.99,
        "is_zoom": True,
        "focals_mm": (24.0, 290.0),
        "default_focal_mm": 50.0,
        "min_t_stop": 2.8,
        "blades": 9,
        "squeeze": 1.0,
        "breathing": 0.10,
        "look_preset": "CLEAN",
    },
}

SHOT_PRESETS = {
    "STREET_HANDOFF": {
        "label": "Multi-Rig Street Handoff (Shoulder -> Vehicle -> Crane -> FPV -> Steadicam)",
        "support": "SHOULDER",
        "duration_s": 12.0,
        "lens_kit": "ANAMORPHIC_2X",
        "focal_mm": 40.0,
        "passes": [
            {"at_s": 2.8, "support": "VEHICLE", "over_s": 0.55},
            {"at_s": 5.4, "support": "CRANE", "over_s": 0.6},
            {"at_s": 7.8, "support": "FPV", "over_s": 0.5},
            {"at_s": 9.8, "support": "STABILIZER", "over_s": 0.6},
        ],
    },
    "SHOULDER_FOLLOW": {
        "label": "Shoulder-Mounted Walking Follow",
        "support": "SHOULDER",
        "duration_s": 5.0,
        "lens_kit": "CLASSIC_S35",
        "focal_mm": 32.0,
        "passes": [],
    },
    "WHIP_REVEAL": {
        "label": "Dolly Push with Overshooting Whip Pan",
        "support": "DOLLY",
        "duration_s": 4.5,
        "lens_kit": "CLASSIC_S35",
        "focal_mm": 40.0,
        "passes": [],
    },
    "CRANE_RISER": {
        "label": "Sweeping Crane Riser Reveal",
        "support": "CRANE",
        "duration_s": 5.5,
        "lens_kit": "LARGE_FORMAT",
        "focal_mm": 35.0,
        "passes": [],
    },
    "FPV_CHASE": {
        "label": "Banking FPV Pursuit Dive",
        "support": "FPV",
        "duration_s": 5.0,
        "lens_kit": "CLASSIC_S35",
        "focal_mm": 18.0,
        "passes": [],
    },
    "STEADICAM_ORBIT": {
        "label": "Steadicam 180-deg Hero Orbit",
        "support": "STABILIZER",
        "duration_s": 6.0,
        "lens_kit": "ANAMORPHIC_2X",
        "focal_mm": 50.0,
        "passes": [],
    },
    "DOLLY_PUSH": {
        "label": "Weighted Studio Dolly Push-In + Rack Pull",
        "support": "DOLLY",
        "duration_s": 4.0,
        "lens_kit": "VINTAGE_FF",
        "focal_mm": 55.0,
        "passes": [],
    },
    "LOW_CHASE_STABILIZER": {
        "label": "Low-Mode Underslung Stabilizer Tracking",
        "support": "LOW_STABILIZER",
        "duration_s": 5.0,
        "lens_kit": "FAST_PRIME_S35",
        "focal_mm": 25.0,
        "passes": [],
    },
    "TRINITY_STAIR_TRANSITION": {
        "label": "Trinity Hybrid Low-to-High Boom Transition",
        "support": "TRINITY",
        "duration_s": 5.5,
        "lens_kit": "LARGE_FORMAT",
        "focal_mm": 35.0,
        "passes": [],
    },
    "ARM_CAR_PURSUIT": {
        "label": "Gyro-Stabilized Arm Car High-Speed Pursuit",
        "support": "ARM_CAR",
        "duration_s": 6.0,
        "lens_kit": "ANAMORPHIC_2X",
        "focal_mm": 40.0,
        "passes": [],
    },
}


def min_t_stop_for_focal(kit_id, focal_mm):
    """Return the optical minimum T-stop for ``kit_id`` at ``focal_mm``."""
    kit = LENS_KITS[str(kit_id).upper()]
    if "wide_min_t_stop" in kit and float(focal_mm) < float(kit.get("wide_cutoff_mm", 30.0)):
        return float(kit["wide_min_t_stop"])
    return float(kit["min_t_stop"])


def snap_focal_to_kit(kit_id, focal_mm):
    """Snap/clamp ``focal_mm`` to the closest valid focal length in ``kit_id``."""
    kit = LENS_KITS[str(kit_id).upper()]
    f = float(focal_mm)
    if kit["is_zoom"]:
        lo, hi = float(kit["focals_mm"][0]), float(kit["focals_mm"][1])
        return max(lo, min(hi, f))
    return float(min(kit["focals_mm"], key=lambda v: abs(float(v) - f)))


def validate_lens_against_kit(kit_id, focal_mm, fstop=None, *, is_zooming=False):
    """Validate focal length, T-stop floor, and prime-zoom constraint against a cinema lens kit."""
    key = str(kit_id).upper()
    if key not in LENS_KITS:
        raise ValueError(f"Unknown lens_kit {kit_id!r}; expected one of {LENS_KIT_IDS}")
    kit = LENS_KITS[key]
    issues = []
    f = float(focal_mm)
    if kit["is_zoom"]:
        lo, hi = float(kit["focals_mm"][0]), float(kit["focals_mm"][1])
        if f < lo - 0.1 or f > hi + 0.1:
            issues.append({
                "code": "lens.length",
                "severity": "LOOK",
                "detail": f"Focal {f:.1f} mm outside {key} range [{lo:g}, {hi:g}] mm",
            })
    else:
        nearest = snap_focal_to_kit(key, f)
        if abs(nearest - f) > 0.25:
            issues.append({
                "code": "lens.length",
                "severity": "LOOK",
                "detail": f"Focal {f:.1f} mm is not a prime in {key} (nearest {nearest:g} mm)",
            })
        if is_zooming:
            issues.append({
                "code": "lens.zoom",
                "severity": "LOOK",
                "detail": f"Zoom curve detected on prime lens kit {key}; switch to CINE_ZOOM for optical zooms",
            })
    if fstop is not None:
        t_floor = min_t_stop_for_focal(key, f)
        if float(fstop) < t_floor - 0.02:
            issues.append({
                "code": "lens.stop",
                "severity": "LOOK",
                "detail": f"Aperture T{float(fstop):.2f} is faster than {key} floor T{t_floor:.1f}",
            })
    return issues


def list_catalog_payload():
    """Pure-Python catalog summary for ``cine_camera_ops(operation='LIST_CATALOG')``."""
    return {
        "supports": {
            k: {
                "category": v["category"],
                "label": v["label"],
                "stands_still": v["stands_still"],
                "head_late_s": v["head_late_s"],
                "usual_mass_kg": v["usual_mass_kg"],
                "limits": dict(v["limits"]),
                "banks": bool(v["give"]["banks"]),
            }
            for k, v in SUPPORT_PROFILES.items()
        },
        "lens_kits": {
            k: {
                "label": v["label"],
                "gate_width_mm": v["gate_width_mm"],
                "is_zoom": v["is_zoom"],
                "focals_mm": list(v["focals_mm"]),
                "min_t_stop": v["min_t_stop"],
                "blades": v["blades"],
                "squeeze": v["squeeze"],
                "breathing": v["breathing"],
                "look_preset": v["look_preset"],
            }
            for k, v in LENS_KITS.items()
        },
        "presets": {k: {"label": v["label"], "support": v["support"], "duration_s": v["duration_s"], "lens_kit": v["lens_kit"]} for k, v in SHOT_PRESETS.items()},
        "framing_sizes": {k: dict(v) for k, v in FRAMING_PROFILES.items()},
    }


MARK_SCHEMA = obj({
    "t": number(0.0, 3600.0, 0.0),
    "position": array(number(-1e5, 1e5), 3, 3, [0.0, -5.0, 1.6]),
    "look_at": nullable(array(number(-1e5, 1e5), 3, 3)),
    "hold_s": number(0.0, 600.0, 0.0),
    "roll_deg": number(-180.0, 180.0, 0.0),
    "focal_mm": nullable(number(6.0, 600.0)),
    "focus_m": nullable(number(0.05, 5000.0)),
    "ease": number(0.05, 0.5, 0.35),
}, required=("t", "position"))

PASS_SCHEMA = obj({
    "at_s": number(0.0, 3600.0, 1.0),
    "support": enum(CAMERA_SUPPORTS, "SHOULDER"),
    "over_s": number(0.05, 10.0, 0.5),
    "manner": enum(OPERATOR_MANNERS, "STEADY"),
    "camera_mass_kg": nullable(number(0.3, 150.0)),
}, required=("at_s", "support"))

WHIP_SCHEMA = obj({
    "at_s": number(0.0, 3600.0, 1.0),
    "duration_s": number(0.05, 30.0, 0.35),
    "look_at": array(number(-1e5, 1e5), 3, 3, [0.0, 0.0, 1.5]),
    "kind": enum(WHIP_KINDS, "WHIP"),
    "overshoot_deg": number(0.0, 15.0, 0.7),
    "settle_s": number(0.0, 5.0, 0.5),
}, required=("at_s", "look_at"))

PULL_SCHEMA = obj({
    "at_s": number(0.0, 3600.0, 1.0),
    "duration_s": number(0.05, 30.0, 0.6),
    "focus_m": nullable(number(0.05, 5000.0)),
    "target_object": nullable(text(64)),
}, required=("at_s",))

ZOOM_SCHEMA = obj({
    "at_s": number(0.0, 3600.0, 1.0),
    "duration_s": number(0.05, 60.0, 1.0),
    "focal_mm": number(6.0, 600.0, 50.0),
}, required=("at_s", "focal_mm"))

OPERATOR_SCHEMA = obj({
    "shake": number(0.0, 4.0, 1.0),
    "breath": number(0.0, 4.0, 1.0),
    "steps": number(0.0, 4.0, 1.0),
    "response": number(0.0, 4.0, 1.0),
    "tremor": number(0.0, 4.0, 1.0),
    "manner": enum(OPERATOR_MANNERS, "STEADY"),
    "camera_mass_kg": nullable(number(0.3, 150.0)),
    "seed": integer(0, 2_000_000_000, 42),
})

ARM_SCHEMA = obj({
    "pivot": nullable(array(number(-1e5, 1e5), 3, 3)),
    "target_object": nullable(text(64)),
})

CINE_CAMERA_SCHEMA = obj({
    "operation": enum(CINE_CAMERA_OPS, "INSPECT"),
    "camera_object": nullable(text(64)),
    "camera_name": text(64, "Angelo_Cine_Camera"),
    "support": nullable(enum(CAMERA_SUPPORTS)),
    "preset": nullable(enum(SHOT_PRESET_IDS)),
    "marks": array(MARK_SCHEMA, 0, 128, []),
    "passes": array(PASS_SCHEMA, 0, 16, []),
    "whips": array(WHIP_SCHEMA, 0, 32, []),
    "pulls": array(PULL_SCHEMA, 0, 32, []),
    "zooms": array(ZOOM_SCHEMA, 0, 32, []),
    "operator": nullable(OPERATOR_SCHEMA),
    "arm": nullable(ARM_SCHEMA),
    "follow_mode": enum(FOLLOW_MODES, "NONE"),
    "target_object": nullable(text(64)),
    "subject_object": nullable(text(64)),
    "framing": nullable(enum(FRAMING_SIZES)),
    "framing_azimuth_deg": nullable(number(-180.0, 180.0)),
    "kerb_smooth": nullable(boolean(False)),
    "follow_offset": nullable(array(number(-1000.0, 1000.0), 3, 3)),
    "keep_objects": array(text(64), 0, 16, []),
    "exclude_objects": array(text(64), 0, 32, []),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "duration_s": nullable(number(0.2, 600.0)),
    "fps": nullable(number(1.0, 240.0)),
    "head_late_s": nullable(number(0.0, 2.0)),
    "lens_kit": nullable(enum(LENS_KIT_IDS)),
    "focal_mm": nullable(number(6.0, 600.0)),
    "fstop": nullable(number(0.7, 64.0)),
    "snap_focal": boolean(True),
    "apply_camera_look": boolean(False),
    "enable_breathing": boolean(True),
    "clearance_radius_m": number(0.02, 2.0, 0.22),
    "check_collisions": boolean(True),
    "check_framing": boolean(True),
    "check_continuity": boolean(True),
    "max_fix_rounds": integer(1, 12, 8),
    "emit_footsteps": boolean(False),
    "create_markers": boolean(True),
    "spawn_gear_proxy": boolean(False),
    "viewport_only_proxy": boolean(True),
    "dry_run": boolean(False),
    "seed": integer(0, 2_000_000_000, 42),
}, required=("operation",))

CINE_CAMERA_SCHEMAS = {"cine_camera_ops": CINE_CAMERA_SCHEMA}
CINE_CAMERA_SCENE_KINDS = frozenset({"cine_camera_ops"})
CINE_CAMERA_MUTATIONS = {
    "cine_camera_ops": ("scene", "object", "camera", "animation", "compositor"),
}
CINE_CAMERA_GEOMETRY_KEEPS = frozenset({"cine_camera_ops"})
CINE_CAMERA_READ_ONLY_OPS = frozenset({
    ("cine_camera_ops", "INSPECT"),
    ("cine_camera_ops", "LIST_CATALOG"),
    ("cine_camera_ops", "AUDIT_CAMERA"),
    ("cine_camera_ops", "AUDIT_STORYBOARD"),
})
CINE_CAMERA_REF_SPECS = {
    "cine_camera_ops": (
        ("camera_object", "target_object", "subject_object"),
        ("keep_objects", "exclude_objects"),
        (("pulls", "target_object"),),
    ),
}
CINE_CAMERA_NOTES = {
    "cine_camera_ops": (
        "cine_camera_ops: Weighted cinematic camera shot compiler (18 physical supports: LOCK/HEAD/SLIDER/DOLLY/"
        "PEDESTAL/JIB/CRANE/SHOULDER/HIP/STABILIZER/LOW_STABILIZER/TRINITY/GIMBAL/VEHICLE/ARM_CAR/DRONE/FPV/"
        "VIRTUAL, 120 Hz spring/gait/banking/kerb-lift dynamics, mid-shot passes, C2 paths, overshooting whip pans, "
        "diopter focus pulls, log-focal zooms, shot-size framing ECU..WIDE/OTS, lagged trail/follow), 96 Hz camera "
        "critic + pan-stutter + BVH mesh clearance + multi-shot continuity cut critic (180-deg cut.line, 30-deg "
        "cut.jump, cut.eyeline, cut.direction in AUDIT_STORYBOARD) + verified bisection AUTO_FIX, 7 Cinema Lens Kits "
        "wired to Camera Look focus breathing, footstep timeline markers, and behind-the-scenes rig proxies."
    ),
}

__all__ = (
    "CAMERA_SUPPORTS",
    "CINE_AUDIT_PROP",
    "CINE_CAMERA_GEOMETRY_KEEPS",
    "CINE_CAMERA_MUTATIONS",
    "CINE_CAMERA_NOTES",
    "CINE_CAMERA_OPS",
    "CINE_CAMERA_READ_ONLY_OPS",
    "CINE_CAMERA_REF_SPECS",
    "CINE_CAMERA_SCENE_KINDS",
    "CINE_CAMERA_SCHEMA",
    "CINE_CAMERA_SCHEMAS",
    "CINE_FOOTSTEPS_PROP",
    "CINE_LENS_PROP",
    "CINE_ORIG_PROP",
    "CINE_PROXY_PROP",
    "CINE_RIG_PROP",
    "CINE_SHOT_PROP",
    "FOLLOW_MODES",
    "FRAMING_PROFILES",
    "FRAMING_SIZES",
    "LENS_KITS",
    "LENS_KIT_IDS",
    "OPERATOR_MANNERS",
    "SHOT_PRESETS",
    "SHOT_PRESET_IDS",
    "SUPPORT_PROFILES",
    "list_catalog_payload",
    "min_t_stop_for_focal",
    "snap_focal_to_kit",
    "validate_lens_against_kit",
)
