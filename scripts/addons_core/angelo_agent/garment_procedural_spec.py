# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts & schemas for Procedural Body-Shell Garment Authoring.

Imports NO ``bpy`` and NO ``numpy`` (``NO_NUMPY_OK``).
"""

from types import MappingProxyType

from .action_schema_types import (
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

NULLABLE_TEXT = nullable(text(128))

BODY_SHELL_ZONES = ("TORSO", "CHEST", "WAIST", "HIP", "ARM_L", "ARM_R", "LEG_L", "LEG_R", "NECK")

PROCEDURAL_GARMENT_OPS = (
    "EXTRACT_BODY_SHELL",
    "RETARGET_BODY_SHAPE",
    "EDGE_GROW",
    "RUFFLE_WAVE_HEM",
    "ADD_ZIPPER",
    "BROKEN_AND_THREAD",
    "ADD_POCKET",
    "SEAM_STITCH_ARRAY",
    "HIDE_COVERED_BODY",
    "STORE_MATERIAL_ATTR",
    "COMPUTE_FACTORS",
)

OPENING_SIDES = ("BOTTOM", "TOP", "LEFT", "RIGHT")
ZIPPER_MODES = ("REAL_ZIPPER", "STILL_ZIPPER")
DISTRESSED_MODES = ("NOISE", "WEIGHT_PAINT")
POCKET_SIDES = ("LEFT_CHEST", "RIGHT_CHEST", "LEFT_HIP", "RIGHT_HIP", "CENTER_FRONT")
STITCH_KINDS = ("STITCH", "BUTTONS", "RIVETS", "SEAM_INDENT")
BODY_OCCLUSION_MODES = ("MASK_GEONODES", "PUSH_IN")
RETARGET_MODES = ("AUTO", "VERTEX_INDEX", "SURFACE_TRANSFER")

ATTR_PART_FACTOR = "angelo_part_factor"
ATTR_XYZ_FACTOR = "angelo_xyz_factor"
ATTR_DIR_FACTOR = "angelo_dir_factor"
ATTR_GROW_STEP = "angelo_grow_step"
ATTR_BROKEN_EDGE = "angelo_broken_edge"
ATTR_BODY_COVERED = "angelo_body_covered"
BODY_MASK_MOD_NAME = "Angelo_HideCoveredBody"
ZIPPER_OPEN_SK = "Angelo_ZipperOpen"

GARMENT_PROCEDURAL_SCHEMA = obj({
    "operation": enum(PROCEDURAL_GARMENT_OPS, "EXTRACT_BODY_SHELL"),
    "body_object": NULLABLE_POINTER,
    "garment_object": NULLABLE_POINTER,
    "target_body_object": NULLABLE_POINTER,
    "zones": array(enum(BODY_SHELL_ZONES), 1, 9, ["TORSO"]),
    "offset_mm": number(0.5, 40.0, 5.0),
    "smooth_iters": integer(0, 16, 4),
    "sample_by": enum(RETARGET_MODES, "AUTO"),
    "blend_factor": number(0.0, 1.0, 1.0),
    "opening": enum(OPENING_SIDES, "BOTTOM"),
    "iterations": integer(1, 16, 4),
    "extrude_mm": number(4.0, 150.0, 32.0),
    "radial_scale": number(0.7, 1.6, 1.04),
    "curve_profile": number(-0.5, 0.5, 0.0),
    "frequency": integer(2, 48, 10),
    "amplitude_mm": number(2.0, 60.0, 16.0),
    "squareness": number(0.0, 1.0, 0.0),
    "zipper_mode": enum(ZIPPER_MODES, "REAL_ZIPPER"),
    "zipper_open": number(0.0, 1.0, 0.35),
    "open_max_width_mm": number(5.0, 160.0, 45.0),
    "outward_tilt_deg": number(0.0, 60.0, 18.0),
    "distress_mode": enum(DISTRESSED_MODES, "NOISE"),
    "seed": integer(0, 9999, 1),
    "noise_scale": number(1.0, 40.0, 6.0),
    "threshold": number(0.2, 0.95, 0.72),
    "thread_count": integer(0, 32, 8),
    "delete_flying": boolean(True),
    "pocket_side": enum(POCKET_SIDES, "LEFT_CHEST"),
    "pocket_width_mm": number(30.0, 220.0, 95.0),
    "pocket_height_mm": number(30.0, 240.0, 110.0),
    "stitch_kind": enum(STITCH_KINDS, "STITCH"),
    "spacing_mm": number(4.0, 80.0, 16.0),
    "occlusion_mode": enum(BODY_OCCLUSION_MODES, "MASK_GEONODES"),
    "margin_mm": number(1.0, 40.0, 10.0),
    "attr_name": NULLABLE_TEXT,
    "blur_iters": integer(0, 8, 2),
}, required=("operation",))

GARMENT_PROCEDURAL_SCHEMAS = {
    "garment_procedural_shell": GARMENT_PROCEDURAL_SCHEMA,
}

GARMENT_PROCEDURAL_KINDS = frozenset(GARMENT_PROCEDURAL_SCHEMAS)

GARMENT_PROCEDURAL_MUTATIONS = {
    "garment_procedural_shell": ("object", "mesh", "modifiers", "materials"),
}

MODE_FIELDS = MappingProxyType({
    "EXTRACT_BODY_SHELL": (("body_object",), ("zones", "offset_mm", "smooth_iters")),
    "RETARGET_BODY_SHAPE": (("body_object", "target_body_object"), ("sample_by", "blend_factor")),
    "EDGE_GROW": ((), ("opening", "iterations", "extrude_mm", "radial_scale", "curve_profile")),
    "RUFFLE_WAVE_HEM": ((), ("opening", "frequency", "amplitude_mm", "squareness")),
    "ADD_ZIPPER": ((), ("zipper_mode", "zipper_open", "open_max_width_mm", "outward_tilt_deg")),
    "BROKEN_AND_THREAD": ((), ("distress_mode", "seed", "noise_scale", "threshold", "thread_count", "delete_flying")),
    "ADD_POCKET": ((), ("pocket_side", "pocket_width_mm", "pocket_height_mm")),
    "SEAM_STITCH_ARRAY": ((), ("stitch_kind", "spacing_mm")),
    "HIDE_COVERED_BODY": (("garment_object",), ("body_object", "occlusion_mode", "margin_mm")),
    "STORE_MATERIAL_ATTR": ((), ("attr_name", "blur_iters")),
    "COMPUTE_FACTORS": ((), ()),
})

GARMENT_PROCEDURAL_NOTES = {
    "garment_procedural_shell": (
        "garment_procedural_shell: pattern-free garment authoring. Fields by operation (* required): "
        "EXTRACT_BODY_SHELL: body_object* (must differ from target) zones offset_mm smooth_iters; "
        "RETARGET_BODY_SHAPE: body_object* target_body_object* sample_by blend_factor; "
        "EDGE_GROW: opening iterations extrude_mm radial_scale curve_profile; "
        "RUFFLE_WAVE_HEM: opening frequency amplitude_mm squareness; "
        "ADD_ZIPPER: zipper_mode zipper_open open_max_width_mm outward_tilt_deg; "
        "BROKEN_AND_THREAD: distress_mode seed noise_scale threshold thread_count delete_flying; "
        "ADD_POCKET: pocket_side pocket_width_mm pocket_height_mm; "
        "SEAM_STITCH_ARRAY: stitch_kind spacing_mm; "
        "HIDE_COVERED_BODY: garment_object* (covering garment; target is body) occlusion_mode margin_mm; "
        "STORE_MATERIAL_ATTR: attr_name blur_iters; COMPUTE_FACTORS: none."
    ),
}


def canonical_garment_procedural_shell(result, _raw=None):
    params, target = result["parameters"], result["target"]
    op = params["operation"]
    if op == "EXTRACT_BODY_SHELL" and (params["body_object"] is None or params["body_object"] == target):
        raise ValueError(
            "EXTRACT_BODY_SHELL requires a separate destination garment target and a distinct body_object so the avatar body mesh is never overwritten in place."
        )
    if params["body_object"] is not None and params["body_object"] == target:
        raise ValueError("garment_procedural_shell body_object must differ from target")
    if params.get("garment_object") is not None and params["garment_object"] == target:
        raise ValueError("garment_procedural_shell garment_object must differ from target")
    if params["target_body_object"] is not None and params["target_body_object"] == target:
        raise ValueError("garment_procedural_shell target_body_object must differ from target")
    if op == "RETARGET_BODY_SHAPE" and (params["body_object"] is None or params["target_body_object"] is None):
        raise ValueError("RETARGET_BODY_SHAPE requires both body_object and target_body_object")
    if op == "HIDE_COVERED_BODY" and params.get("garment_object") is None and params["body_object"] is None:
        raise ValueError("HIDE_COVERED_BODY requires garment_object (the covering clothing mesh; target is the body mesh to mask)")


def garment_procedural_spec_rules():
    return {"garment_procedural_shell": canonical_garment_procedural_shell}


def garment_procedural_references(operation):
    if operation["kind"] not in GARMENT_PROCEDURAL_KINDS:
        return []
    params = operation["parameters"]
    refs = []
    for key in ("body_object", "garment_object", "target_body_object"):
        if params.get(key) is not None:
            refs.append(params[key])
    return refs


def garment_procedural_work_counts(kind, _params, base_counts):
    v, e, f = base_counts
    if kind not in GARMENT_PROCEDURAL_KINDS:
        return v, e, f
    return v * 2, e * 2, f * 2
