# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Maker 3D Print Prep (NO_NUMPY_OK)."""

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

PRINT_PREP_OPS = (
    "OVERHANG_HEATMAP",
    "HEATMAP_CLEAR",
    "HOLLOW_AND_DRAIN",
    "KEYED_CUT_SPLIT",
    "EXPORT_MULTIFILAMENT_3MF",
    "FASTENER_SPEC",
    "THREADED_BOLT",
    "THREADED_NUT",
    "INSERT_POCKET",
    "SNAP_FIT",
    "LIVING_HINGE",
    "GRIDFINITY_BIN",
    "GRIDFINITY_BASEPLATE",
)
KEY_TYPES = ("DOWEL_PIN", "DOVETAIL")
CUT_AXES = ("X", "Y", "Z")
METRIC_SIZES = ("M2", "M2.5", "M3", "M4", "M5", "M6", "M8", "M10", "M12", "M16", "M20")
PRINT_PROCESSES = ("FDM", "SLA", "SLS", "CNC")
PRINT_MATERIALS = ("PLA", "PETG", "ABS", "ASA", "NYLON", "PP", "TPU")

PRINT_PREP_SCHEMA = obj({
    "operation": enum(PRINT_PREP_OPS, "OVERHANG_HEATMAP"),
    "target_object": nullable(text(255)),
    "overhang_angle_deg": number(15.0, 80.0, 45.0),
    "wall_thickness_mm": number(0.6, 25.0, 2.5),
    "drain_hole_diameter_mm": number(1.5, 30.0, 5.0),
    "drain_hole_count": integer(0, 6, 2),
    "cut_axis": enum(CUT_AXES, "Z"),
    "cut_offset_m": number(-10.0, 10.0, 0.0),
    "key_type": enum(KEY_TYPES, "DOWEL_PIN"),
    "key_diameter_mm": number(2.0, 30.0, 6.0),
    "key_height_mm": number(2.0, 40.0, 8.0),
    "clearance_mm": nullable(number(0.02, 1.5)),
    "filament_slots": integer(1, 8, 4),
    "auto_band_zones": boolean(False),
    "output_path": nullable(text(512)),
    "unit": enum(("millimeter", "centimeter", "meter", "inch"), "millimeter"),
    # Functional Maker Kit (#7)
    "name": nullable(text(255)),
    "size": enum(METRIC_SIZES, "M6"),
    "process": enum(PRINT_PROCESSES, "FDM"),
    "material": enum(PRINT_MATERIALS, "PETG"),
    "length_mm": number(3.0, 250.0, 20.0),
    "width_mm": number(2.0, 200.0, 8.0),
    "thickness_mm": number(0.25, 20.0, 1.8),
    "deflection_mm": number(0.2, 15.0, 1.5),
    "hinge_len_mm": number(2.0, 40.0, 6.0),
    "hinge_thick_mm": number(0.25, 4.0, 0.5),
    "bore_mm": nullable(number(1.5, 30.0)),
    "depth_mm": nullable(number(2.0, 40.0)),
    "chamfer_mm": nullable(number(0.0, 4.0)),
    "location": nullable(array(number(-1000.0, 1000.0), 3, 3)),
    "normal": nullable(array(number(-1.0, 1.0), 3, 3)),
    "units": array(integer(1, 16), 2, 3, [1, 1, 3]),
    "stacking_lip": boolean(True),
    "magnet_holes": boolean(True),
    "with_screw_holes": boolean(True),
    "apply_boolean_to_target": boolean(False),
}, required=("operation",))

PRINT_PREP_SCHEMAS = {"print_prep_ops": PRINT_PREP_SCHEMA}
PRINT_PREP_SCENE_KINDS = {"print_prep_ops"}
PRINT_PREP_READ_ONLY_OPS = frozenset({"FASTENER_SPEC"})
PRINT_PREP_MUTATIONS = {"print_prep_ops": ("scene", "object", "mesh", "materials", "modifiers")}
PRINT_PREP_NOTES = {
    "print_prep_ops": (
        "print_prep_ops: Maker 3D print prep & Functional Maker Kit — overhang heatmap, hollowing + drain holes, "
        "keyed cut-and-pin splitting, multi-filament .3mf export, plus tolerance-compensated watertight ISO Metric "
        "Bolts/Nuts (M2-M20), Heat-Set Brass Insert Pockets, strain-checked Cantilever Snap-Fits & Living Hinges, "
        "and exact 42x7 mm Parametric Gridfinity Bins & Baseplates."
    ),
}
PRINT_PREP_GEOMETRY_KEEPS = set()
