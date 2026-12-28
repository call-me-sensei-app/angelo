# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Architecture & Interior Design Suite (NO_NUMPY_OK)."""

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

ARCH_INTERIOR_OPS = (
    "FLOOR_PLAN_TO_BIM",
    "ONE_CLICK_INTERIOR_SHOT",
    "CUTAWAY_RESTORE",
    "FLOOR_GENERATOR",
    "MOLDING_MILLWORK",
    "FFE_SCHEDULE",
    "DESIGN_TAKES_360",
)

FLOOR_PATTERNS = ("HERRINGBONE", "CHEVRON", "STAGGERED_PLANK")
MILLWORK_TYPES = ("BASEBOARD", "CROWN_MOLDING", "BASE_CABINET", "WALL_CABINET", "BOOKSHELF", "KITCHEN_ISLAND")
KELVIN_PRESETS = ("WARM_2700K", "NEUTRAL_3500K", "DAYLIGHT_5000K", "OVERCAST_6500K")
PROVENANCE_TAGS = ("MEASURED", "INFERRED", "USER_CONFIRMED")

ARCH_INTERIOR_SCHEMA = obj({
    "operation": enum(ARCH_INTERIOR_OPS, "FLOOR_GENERATOR"),
    "room_name": text(64, "LivingRoom"),
    "room_polygon": array(array(number(-1000.0, 1000.0), 2, 2), 0, 64, []),
    "wall_height_m": number(1.8, 12.0, 2.8),
    "wall_thickness_m": number(0.06, 0.8, 0.18),
    "scale_m_per_unit": number(0.0001, 100.0, 1.0),
    "provenance": enum(PROVENANCE_TAGS, "MEASURED"),
    "dxf_path": nullable(text(512)),
    "camera_location": array(number(-1000.0, 1000.0), 3, 3, [0.0, -3.2, 1.5]),
    "camera_target": array(number(-1000.0, 1000.0), 3, 3, [0.0, 1.0, 1.4]),
    "focal_length_mm": number(14.0, 120.0, 24.0),
    "kelvin_preset": enum(KELVIN_PRESETS, "WARM_2700K"),
    "cutaway_walls": array(text(64), 0, 32, []),
    "floor_pattern": enum(FLOOR_PATTERNS, "HERRINGBONE"),
    "room_width_m": number(0.5, 100.0, 4.5),
    "room_depth_m": number(0.5, 100.0, 3.6),
    "plank_length_m": number(0.15, 3.0, 0.60),
    "plank_width_m": number(0.04, 0.5, 0.12),
    "plank_gap_m": number(0.0005, 0.02, 0.002),
    "millwork_type": enum(MILLWORK_TYPES, "BASE_CABINET"),
    "millwork_width_m": number(0.3, 12.0, 2.4),
    "millwork_height_m": number(0.04, 4.0, 0.88),
    "millwork_depth_m": number(0.01, 2.0, 0.60),
    "module_count": integer(1, 16, 4),
    "output_dir": nullable(text(512)),
    "takes": array(text(32), 0, 8, ["Take_A_WarmOak", "Take_B_NordicWhite", "Take_C_DarkWalnut"]),
}, required=("operation",))

ARCH_INTERIOR_SCHEMAS = {"arch_interior_suite": ARCH_INTERIOR_SCHEMA}
ARCH_INTERIOR_SCENE_KINDS = {"arch_interior_suite"}
ARCH_INTERIOR_MUTATIONS = {"arch_interior_suite": ("scene", "object", "mesh", "materials", "camera", "light")}
ARCH_INTERIOR_NOTES = {
    "arch_interior_suite": (
        "arch_interior_suite: calibrated 2D floor plan to editable BIM shell with provenance tags, 1-click "
        "2-point interior architectural shot + GI-safe camera-ray wall cutaway + Kelvin lighting, parametric "
        "FloorGenerator (herringbone/chevron/plank), molding & cabinetry millwork, room area & FF&E CSV/JSON "
        "schedules, and interactive 360° A/B/C design takes & WebGPU product configurator."
    ),
}
ARCH_INTERIOR_GEOMETRY_KEEPS = set()
