# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts & schemas for Procedural Body-Shell Garment Authoring.

Imports NO ``bpy`` and NO ``numpy`` (``NO_NUMPY_OK``).
"""

from types import MappingProxyType

from .action_schema_types import (
    ALIAS,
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
from .cloth_fabric_library import FABRIC_PRESETS
from .studios.yarn_tailoring.spec import (
    DEFAULT_YARN_MAX_POINTS,
    HARD_YARN_MAX_POINTS,
    MAX_YARN_SPACING_MM,
    MIN_YARN_SPACING_MM,
    PLEAT_STYLES,
    YARN_COVERAGE_MODES,
    YARN_RENDER_MODES,
    YARN_WEAVE_PATTERNS,
)
from .studios.parametric_character.spec import (
    COSTUME_TRIM_KINDS,
    TIER_PRESETS,
    TRIM_ANCHOR_ZONES,
)
from .studios.tailor.spec import (
    DEFAULT_ALLOWANCE_WIDTH_MM,
    MAX_ALLOWANCE_WIDTH_MM,
    MAX_FOLD_DEG,
    MAX_FOLD_STIFFNESS,
    MAX_FV_GROOVE_MM,
    MAX_FV_PIPING_MM,
    MAX_FV_PLIES,
    MAX_FV_THICKNESS_MM,
    MAX_TACK_MASS_G,
    MAX_TOPSTITCH_BEND_MULT,
    MIN_ALLOWANCE_WIDTH_MM,
    MIN_FOLD_DEG,
    MIN_FOLD_STIFFNESS,
    SEAM_ALLOWANCE_MODES,
    SEAM_ALLOWANCE_SIDES,
    SEAM_FOLD_DIRECTIONS,
    TRIM_TACK_KINDS,
)

NULLABLE_TEXT = nullable(text(128))
RGBA_COLOR = lambda default: array(number(0.0, 1.0), 4, 4, default)  # noqa: E731

BODY_SHELL_ZONES = ("TORSO", "CHEST", "WAIST", "HIP", "ARM_L", "ARM_R", "LEG_L", "LEG_R", "NECK")

PROCEDURAL_GARMENT_OPS = (
    "EXTRACT_BODY_SHELL",
    "RETARGET_BODY_SHAPE",
    "EDGE_GROW",
    "RUFFLE_WAVE_HEM",
    "SEW_GATHER_FOLDS",
    "ADD_ZIPPER",
    "BROKEN_AND_THREAD",
    "ADD_POCKET",
    "SEAM_STITCH_ARRAY",
    "HIDE_COVERED_BODY",
    "STORE_MATERIAL_ATTR",
    "COMPUTE_FACTORS",
    "YARN_WEAVE_ADD",
    "YARN_WEAVE_REMOVE",
    "YARN_WEAVE_INSPECT",
    "MULTI_TIER_SKIRT",
    "COSTUME_TRIM_ADD",
    "COSTUME_TRIM_INSPECT",
    "COSTUME_TRIM_REMOVE",
    "FINISHED_VIEW_BUILD",
    "FINISHED_VIEW_REMOVE",
    "FINISHED_VIEW_INSPECT",
    "SEAM_ALLOWANCE_SET",
    "TOPSTITCH_ADD",
    "TOPSTITCH_REMOVE",
    "TRIM_TACK_ADD",
    "TRIM_TACK_REMOVE",
    "TAILOR_INSPECT",
)

OPENING_SIDES = ("BOTTOM", "TOP", "LEFT", "RIGHT", "FRONT", "BACK", "LOOP_NORMAL")
ZIPPER_MODES = ("REAL_ZIPPER", "STILL_ZIPPER")
DISTRESSED_MODES = ("NOISE", "WEIGHT_PAINT")
POCKET_SIDES = ("LEFT_CHEST", "RIGHT_CHEST", "LEFT_HIP", "RIGHT_HIP", "CENTER_FRONT")
STITCH_KINDS = ("STITCH", "BUTTONS", "RIVETS", "SEAM_INDENT")
BODY_OCCLUSION_MODES = ("MASK_GEONODES", "PUSH_IN")
RETARGET_MODES = ("AUTO", "VERTEX_INDEX", "SURFACE_TRANSFER")
GATHER_MODES = ("AUTO", "SKIRT_GATHER", "BRIDGE_RIMS", "SURFACE_TUCKS")
TUCK_PATTERNS = ("RADIAL", "STAGGERED_TUCKS", "DIRECTIONAL_PLEATS")
TUCK_TARGETS = ("OPENING", "MID_BAND", "SELECTION", "VERTEX_GROUP")
SEAM_FINISH_MODES = ("AUTO", "BRIDGE_FACES", "KEEP_THREADS", "REMOVE")
ANCHOR_PIN_MODES = ("ANCHOR_ISLAND", "TOP_BAND", "EXISTING_ONLY", "NONE")
FLOOR_MODES = ("AUTO", "ON", "OFF")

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
    "iterations": integer(1, 28, 10),
    "extrude_mm": number(4.0, 150.0, 32.0),
    "radial_scale": number(0.7, 1.8, 1.12),
    "curve_profile": number(-0.5, 0.5, 0.0),
    "frequency": integer(2, 48, 10),
    "amplitude_mm": number(2.0, 60.0, 16.0),
    "squareness": number(0.0, 1.0, 0.0),
    "gather_mode": enum(GATHER_MODES, "AUTO"),
    "tuck_target": enum(TUCK_TARGETS, "OPENING"),
    "tuck_vertex_group": NULLABLE_TEXT,
    "gather_ratio": number(1.05, 3.0, 1.8),
    "panel_length_mm": number(30.0, 1400.0, 340.0),
    "panel_resolution_mm": nullable(number(8.0, 60.0)),
    "tuck_pattern": enum(TUCK_PATTERNS, "STAGGERED_TUCKS"),
    "tuck_bias": number(0.0, 1.0, 0.35),
    "seam_finish": enum(SEAM_FINISH_MODES, "AUTO"),
    "anchor_pin_mode": enum(ANCHOR_PIN_MODES, "ANCHOR_ISLAND"),
    "simulate_gather": boolean(True),
    "sim_frames": integer(4, 120, 18),
    "stitch_stiffness": number(100.0, 6000.0, 1800.0),
    "remove_loose_edges": nullable({"type": "boolean"}),
    "has_floor": enum(FLOOR_MODES, "AUTO"),
    "fabric_preset": nullable(enum(FABRIC_PRESETS)),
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
    "weave_pattern": enum(YARN_WEAVE_PATTERNS, "TWILL_2_2"),
    "warp_spacing_mm": nullable(number(MIN_YARN_SPACING_MM, MAX_YARN_SPACING_MM)),
    "weft_spacing_mm": nullable(number(MIN_YARN_SPACING_MM, MAX_YARN_SPACING_MM)),
    "yarn_radius_mm": nullable(number(0.05, 6.0)),
    "crimp_mm": nullable(number(0.0, 5.0)),
    "ply_twist": number(0.0, 1.0, 0.25),
    "slub_variation": number(0.0, 0.5, 0.12),
    "coverage": enum(YARN_COVERAGE_MODES, "FULL"),
    "roi_uv_center": nullable(array(number(-100.0, 100.0), 2, 2)),
    "roi_size_mm": number(10.0, 600.0, 80.0),
    "warp_color": RGBA_COLOR([0.07, 0.10, 0.22, 1.0]),
    "weft_color": RGBA_COLOR([0.09, 0.12, 0.26, 1.0]),
    "hem_stripes": integer(0, 6, 0),
    "stripe_width_mm": number(0.5, 80.0, 8.0),
    "stripe_offset_mm": number(0.0, 300.0, 18.0),
    "stripe_color": RGBA_COLOR([0.94, 0.94, 0.96, 1.0]),
    "plaid_pitch_mm": number(0.0, 200.0, 0.0),
    "fuzz_density": number(0.0, 1.0, 0.0),
    "fuzz_length_mm": number(0.2, 8.0, 1.2),
    "render_mode": enum(YARN_RENDER_MODES, "CURVES"),
    "tube_sides": integer(3, 12, 6),
    "viewport_preview_stride": integer(1, 8, 2),
    "max_points": integer(2000, HARD_YARN_MAX_POINTS, DEFAULT_YARN_MAX_POINTS),
    "uv_map": NULLABLE_TEXT,
    "alias": ALIAS,
    "tier_preset": enum(TIER_PRESETS, "IDOL_4_TIER"),
    "tier_count": nullable(integer(1, 5)),
    "tier_radial_gap_mm": number(3.0, 25.0, 8.0),
    "tier_colors": array(array(number(0.0, 1.0), 4, 4), 0, 5, []),
    "pleat_count": integer(4, 32, 12),
    "pleat_style": enum(PLEAT_STYLES, "KNIFE"),
    "pleat_depth_ratio": nullable(number(0.15, 0.95)),
    "trim_kind": enum(COSTUME_TRIM_KINDS, "RIBBON_BOW"),
    "trim_zone": enum(TRIM_ANCHOR_ZONES, "CHEST_CENTER"),
    "trim_scale": number(0.25, 3.0, 1.0),
    "trim_count": integer(1, 12, 3),
    "trim_color": RGBA_COLOR([0.90, 0.24, 0.52, 1.0]),
    "trim_secondary_color": RGBA_COLOR([0.96, 0.80, 0.28, 1.0]),
    "mirror_x": boolean(True),
    "custom_point": nullable(array(number(-100.0, 100.0), 3, 3)),
    "fv_smoothness": integer(0, 3, 1),
    "fv_thickness_mm": number(0.0, MAX_FV_THICKNESS_MM, 2.0),
    "fv_plies": integer(1, MAX_FV_PLIES, 1),
    "fv_seam_lines": boolean(True),
    "fv_seam_groove_mm": number(0.0, MAX_FV_GROOVE_MM, 0.8),
    "fv_piping_mm": number(0.0, MAX_FV_PIPING_MM, 0.0),
    "fv_stitch_dents": number(0.0, 1.0, 0.5),
    "fv_handmade": number(0.0, 1.0, 0.0),
    "fv_closure_tol_m": number(0.0005, 0.1, 0.015),
    "fv_lining_material": NULLABLE_TEXT,
    "fv_facing_group": NULLABLE_TEXT,
    "fv_edge_material": NULLABLE_TEXT,
    "seam_id": nullable(text(48)),
    "allowance_mode": enum(SEAM_ALLOWANCE_MODES, "PRESSED_OPEN"),
    "allowance_width_mm": number(MIN_ALLOWANCE_WIDTH_MM, MAX_ALLOWANCE_WIDTH_MM, DEFAULT_ALLOWANCE_WIDTH_MM),
    "allowance_side": enum(SEAM_ALLOWANCE_SIDES, "BOTH"),
    "seam_fold_deg": nullable(number(MIN_FOLD_DEG, MAX_FOLD_DEG)),
    "fold_direction": enum(SEAM_FOLD_DIRECTIONS, "OUTWARD"),
    "fold_stiffness_mult": number(MIN_FOLD_STIFFNESS, MAX_FOLD_STIFFNESS, 10.0),
    "seam_verts": array(integer(0, 1000000), 0, 2048, []),
    "topstitch_id": nullable(text(48)),
    "topstitch_edges": array(array(integer(0, 1000000), 2, 2), 0, 512, []),
    "topstitch_stretch_nm": number(10.0, 20000.0, 1800.0),
    "topstitch_shorten": number(-0.25, 0.55, 0.0),
    "topstitch_bend_mult": number(1.0, MAX_TOPSTITCH_BEND_MULT, 2.5),
    "tack_id": nullable(text(48)),
    "tack_kind": enum(TRIM_TACK_KINDS, "BUTTON"),
    "tack_mass_grams": nullable(number(0.1, MAX_TACK_MASS_G)),
    "tack_anchor_tri": integer(0, 2000000, 0),
    "tack_barycentric": nullable(array(number(0.0, 1.0), 3, 3)),
    "tack_object": NULLABLE_POINTER,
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
    "SEW_GATHER_FOLDS": ((), (
        "body_object", "garment_object", "gather_mode", "opening", "tuck_target", "tuck_vertex_group",
        "gather_ratio", "panel_length_mm", "panel_resolution_mm", "radial_scale", "iterations",
        "tuck_pattern", "tuck_bias", "seam_finish", "anchor_pin_mode", "simulate_gather", "sim_frames",
        "stitch_stiffness", "remove_loose_edges", "has_floor", "fabric_preset",
    )),
    "ADD_ZIPPER": ((), ("zipper_mode", "zipper_open", "open_max_width_mm", "outward_tilt_deg")),
    "BROKEN_AND_THREAD": ((), ("distress_mode", "seed", "noise_scale", "threshold", "thread_count", "delete_flying")),
    "ADD_POCKET": ((), ("pocket_side", "pocket_width_mm", "pocket_height_mm")),
    "SEAM_STITCH_ARRAY": ((), ("stitch_kind", "spacing_mm")),
    "HIDE_COVERED_BODY": (("garment_object",), ("body_object", "occlusion_mode", "margin_mm")),
    "STORE_MATERIAL_ATTR": ((), ("attr_name", "blur_iters")),
    "COMPUTE_FACTORS": ((), ()),
    "YARN_WEAVE_ADD": ((), (
        "weave_pattern", "warp_spacing_mm", "weft_spacing_mm", "yarn_radius_mm", "crimp_mm",
        "ply_twist", "slub_variation", "coverage", "roi_uv_center", "roi_size_mm",
        "warp_color", "weft_color", "hem_stripes", "stripe_width_mm", "stripe_offset_mm",
        "stripe_color", "plaid_pitch_mm", "fuzz_density", "fuzz_length_mm",
        "render_mode", "tube_sides", "viewport_preview_stride", "max_points", "uv_map", "seed",
    )),
    "YARN_WEAVE_REMOVE": ((), ()),
    "YARN_WEAVE_INSPECT": ((), ()),
    "MULTI_TIER_SKIRT": (("body_object",), (
        "tier_preset", "tier_count", "tier_radial_gap_mm", "tier_colors", "pleat_count", "pleat_style", "pleat_depth_ratio", "panel_length_mm", "offset_mm",
    )),
    "COSTUME_TRIM_ADD": ((), (
        "alias", "trim_kind", "trim_zone", "trim_scale", "trim_count", "trim_color", "trim_secondary_color", "mirror_x", "custom_point",
    )),
    "COSTUME_TRIM_INSPECT": ((), ()),
    "COSTUME_TRIM_REMOVE": ((), ()),
    "FINISHED_VIEW_BUILD": ((), (
        "fv_smoothness", "fv_thickness_mm", "fv_plies", "fv_seam_lines", "fv_seam_groove_mm", "fv_piping_mm",
        "fv_stitch_dents", "fv_handmade", "fv_closure_tol_m", "fv_lining_material", "fv_facing_group", "fv_edge_material",
    )),
    "FINISHED_VIEW_REMOVE": ((), ()),
    "FINISHED_VIEW_INSPECT": ((), ()),
    "SEAM_ALLOWANCE_SET": ((), (
        "seam_id", "allowance_mode", "allowance_width_mm", "allowance_side",
        "seam_fold_deg", "fold_direction", "fold_stiffness_mult", "seam_verts",
    )),
    "TOPSTITCH_ADD": ((), ("topstitch_id", "topstitch_edges", "topstitch_stretch_nm", "topstitch_shorten", "topstitch_bend_mult")),
    "TOPSTITCH_REMOVE": ((), ("topstitch_id",)),
    "TRIM_TACK_ADD": ((), ("tack_id", "tack_kind", "tack_mass_grams", "tack_anchor_tri", "tack_barycentric", "tack_object")),
    "TRIM_TACK_REMOVE": ((), ("tack_id",)),
    "TAILOR_INSPECT": ((), ()),
})

GARMENT_PROCEDURAL_NOTES = {
    "garment_procedural_shell": (
        "garment_procedural_shell: pattern-free garment authoring. Fields by operation (* required): "
        "EXTRACT_BODY_SHELL: body_object* (must differ from target) zones offset_mm smooth_iters; "
        "RETARGET_BODY_SHAPE: body_object* target_body_object* sample_by blend_factor; "
        "EDGE_GROW: opening iterations extrude_mm radial_scale curve_profile; "
        "RUFFLE_WAVE_HEM: opening frequency amplitude_mm squareness; "
        "SEW_GATHER_FOLDS: gather_mode (AUTO|SKIRT_GATHER|BRIDGE_RIMS|SURFACE_TUCKS) garment_object (2nd skirt mesh) "
        "opening (BOTTOM|TOP|LEFT|RIGHT|FRONT|BACK|LOOP_NORMAL) tuck_target (OPENING|MID_BAND|SELECTION|VERTEX_GROUP) "
        "tuck_vertex_group gather_ratio panel_length_mm panel_resolution_mm radial_scale iterations "
        "tuck_pattern (RADIAL|STAGGERED_TUCKS|DIRECTIONAL_PLEATS) tuck_bias seam_finish (AUTO|BRIDGE_FACES|KEEP_THREADS|REMOVE) "
        "anchor_pin_mode (ANCHOR_ISLAND|TOP_BAND|EXISTING_ONLY|NONE) simulate_gather sim_frames (4..120) "
        "stitch_stiffness has_floor (AUTO|ON|OFF) body_object fabric_preset; "
        "ADD_ZIPPER: zipper_mode zipper_open open_max_width_mm outward_tilt_deg; "
        "BROKEN_AND_THREAD: distress_mode seed noise_scale threshold thread_count delete_flying; "
        "ADD_POCKET: pocket_side pocket_width_mm pocket_height_mm; "
        "SEAM_STITCH_ARRAY: stitch_kind spacing_mm; "
        "HIDE_COVERED_BODY: garment_object* (covering garment; target is body) occlusion_mode margin_mm; "
        "STORE_MATERIAL_ATTR: attr_name blur_iters; COMPUTE_FACTORS: none; "
        "YARN_WEAVE_ADD: render-time non-destructive 3D warp/weft/knit yarn Geometry Nodes binder on UVMap "
        "(weave_pattern=PLAIN|TWILL_2_2|TWILL_3_1|SATIN_4|BASKET_2_2|JERSEY_KNIT|RIB_KNIT, warp_spacing_mm, "
        "weft_spacing_mm, yarn_radius_mm, crimp_mm, coverage=FULL|ROI_PATCH, roi_size_mm, warp_color, weft_color, "
        "hem_stripes, stripe_width_mm, stripe_offset_mm, stripe_color, plaid_pitch_mm, fuzz_density, "
        "render_mode=CURVES|TUBE_MESH, viewport_preview_stride, max_points); "
        "YARN_WEAVE_REMOVE: remove companion yarn object; YARN_WEAVE_INSPECT (read-only): inspect UV & yarn weave state; "
        "MULTI_TIER_SKIRT: coaxial crossing-free multi-tier pleated bell skirt (body_object*, tier_preset, tier_count, "
        "tier_radial_gap_mm, tier_colors, pleat_count, panel_length_mm); "
        "COSTUME_TRIM_ADD: barycentric-Darboux-anchored haberdashery trims (trim_kind=RIBBON_BOW|BRAIDED_CORD|"
        "EPAULETTE_FRINGE|LACE_RUFFLE|STAR_ORNAMENT, trim_zone, trim_scale, trim_count, trim_color, mirror_x); "
        "COSTUME_TRIM_INSPECT (read-only) & COSTUME_TRIM_REMOVE: inspect/remove anchored costume trims; "
        "FINISHED_VIEW_BUILD/REMOVE/INSPECT (read-only): non-destructive GeometryNodeMergePoints exact-seam-ID weld, "
        "Subsurf, seam grooves/stitch dents & Solidify thickness/plies/lining/facing; "
        "TOPSTITCH_ADD: elastic topstitch IPC tension struts; TRIM_TACK_ADD: barycentric-weighted rigid trim tacks."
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
    if op == "MULTI_TIER_SKIRT":
        if params["body_object"] is None or params["body_object"] == target:
            raise ValueError("MULTI_TIER_SKIRT requires a distinct body_object")
        tc = params.get("tier_count")
        if str(params.get("tier_preset") or "NONE").upper() == "NONE" and (tc is None or int(tc) < 2):
            raise ValueError("MULTI_TIER_SKIRT requires tier_preset != 'NONE' or tier_count >= 2")
    if op == "COSTUME_TRIM_ADD" and str(params.get("trim_zone") or "").upper() == "CUSTOM_POINT" and params.get("custom_point") is None:
        raise ValueError("COSTUME_TRIM_ADD with trim_zone='CUSTOM_POINT' requires custom_point=[x, y, z]")


def garment_procedural_spec_rules():
    return {"garment_procedural_shell": canonical_garment_procedural_shell}


def garment_procedural_references(operation):
    if operation["kind"] not in GARMENT_PROCEDURAL_KINDS:
        return []
    params = operation["parameters"]
    refs = []
    for key in ("body_object", "garment_object", "target_body_object", "tack_object"):
        if params.get(key) is not None:
            refs.append(params[key])
    return refs


def garment_procedural_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind not in GARMENT_PROCEDURAL_KINDS:
        return v, e, f
    if params and params.get("operation") == "SEW_GATHER_FOLDS":
        ratio = max(1.0, float(params.get("gather_ratio") or 1.8))
        frames = max(1, int(params.get("sim_frames") or 18)) if params.get("simulate_gather", True) else 1
        mult = max(2, min(14, int(round(ratio * (1 + frames // 6)))))
        return v * mult, e * mult, f * mult
    if params and params.get("operation") == "YARN_WEAVE_ADD":
        pts = max(2000, min(HARD_YARN_MAX_POINTS, int(params.get("max_points") or DEFAULT_YARN_MAX_POINTS)))
        rmode = str(params.get("render_mode") or "CURVES").upper()
        sides = max(3, min(12, int(params.get("tube_sides") or 6))) if rmode == "TUBE_MESH" else 1
        eval_v = min(HARD_YARN_MAX_POINTS, pts * sides)
        return max(v, eval_v), max(e, eval_v), max(f, eval_v if rmode == "TUBE_MESH" else f)
    if params and params.get("operation") in (
        "YARN_WEAVE_REMOVE", "YARN_WEAVE_INSPECT", "COSTUME_TRIM_INSPECT", "COSTUME_TRIM_REMOVE",
        "FINISHED_VIEW_REMOVE", "FINISHED_VIEW_INSPECT", "SEAM_ALLOWANCE_SET",
        "TOPSTITCH_ADD", "TOPSTITCH_REMOVE", "TRIM_TACK_ADD", "TRIM_TACK_REMOVE", "TAILOR_INSPECT",
    ):
        return v, e, f
    if params and params.get("operation") == "FINISHED_VIEW_BUILD":
        raw_sm = params.get("fv_smoothness")
        lvl = max(0, min(3, 1 if raw_sm is None else int(raw_sm)))
        mult = 1 << (lvl * 2)
        return v * mult, e * mult, f * mult
    if params and params.get("operation") == "MULTI_TIER_SKIRT":
        n_t = max(2, int(params.get("tier_count") or 4))
        n_p = max(4, int(params.get("pleat_count") or 12))
        est_f = n_t * n_p * 64
        return max(v, est_f + 200), max(e, est_f * 2), max(f, est_f)
    if params and params.get("operation") == "COSTUME_TRIM_ADD":
        cnt = max(1, int(params.get("trim_count") or 3))
        est_f = 400 * cnt * (2 if params.get("mirror_x", True) else 1)
        return max(v, est_f), max(e, est_f * 2), max(f, est_f)
    return v * 2, e * 2, f * 2
