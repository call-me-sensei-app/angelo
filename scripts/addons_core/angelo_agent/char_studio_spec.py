# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed schemas and presets for Angelo v3.3.0 Character & Textile Studio (NO_NUMPY_OK).

Defines 6 scene-program verbs inspired by clean-room parametric character & textile workflows:
- ``char_measure``: read-only anthropometric tape survey, extremity metrics & canonical camera presets
- ``char_proportion_sculpt``: smooth parametric body shaping + Woodbury/GN measurement pinning
- ``char_extremity_detail``: foot/hand soft tissue, multi-chamber plantar squash & nail-bed grooves
- ``char_skin_reduce``: exact combinatorial simplex-QP motion-fitted <=4-bone skin weight reduction
- ``garment_textile_bake``: export-ready procedural weave/knit/lace/sheer PBR maps + striped hem
- ``garment_fit_map``: per-panel strain%/proximity fit-map heatmap + chord-compensated clearance
"""

from .action_schema_types import (
    NULLABLE_POINTER,
    POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)
from .studios.parametric_character.spec import CROSS_SECTION_ROW_SCHEMA, MAX_CROSS_SECTION_ROWS

TEXTILE_PROP = "angelo_garment_textile_v1"
FIT_MAP_ATTR_DEFAULT = "Angelo_FitMap"

MEASURE_SPACES = ("WORLD", "LOCAL")
FACING_AXES = ("AUTO", "-Y", "+Y", "+X", "-X")
EXTREMITY_REGIONS = ("AUTO", "FEET", "HANDS", "BOTH")
EXTREMITY_SIDES = ("BOTH", "LEFT", "RIGHT")
SKIN_POSE_SUITES = ("AUTO_HUMANOID", "ACTIVE_ACTION", "BOTH")
WEAVE_TYPES = (
    "PLAIN_WEAVE",
    "TWILL_DENIM",
    "SATIN",
    "RIB_KNIT",
    "JERSEY_KNIT",
    "HOSIERY_SHEER",
    "LACE_FLORAL",
    "WOOL_LOOPS",
)
NORMAL_FORMATS = ("OPENGL", "DIRECTX")
FIT_MAP_MODES = ("STRAIN", "CONTACT", "COMBINED")
CANONICAL_CAMERA_PRESETS = (
    "FULL_FRONT",
    "FULL_THREE_QUARTER",
    "FULL_LEFT",
    "FULL_BACK",
    "HEAD",
    "EYES",
    "MOUTH",
    "TORSO",
    "HIPS",
    "HAND_L",
    "HAND_R",
    "FOOT_L",
    "FOOT_R",
)

WEAVE_PRESET_SPECS = {
    "PLAIN_WEAVE": {"label": "Plain Weave", "roughness": 0.78, "sheen": 0.28, "relief": 0.55, "pitch_mm": 1.1, "alpha": False},
    "TWILL_DENIM": {"label": "Twill / Denim", "roughness": 0.80, "sheen": 0.22, "relief": 0.85, "pitch_mm": 1.4, "alpha": False},
    "SATIN": {"label": "Silk Satin", "roughness": 0.30, "sheen": 0.45, "relief": 0.32, "pitch_mm": 0.75, "alpha": False},
    "RIB_KNIT": {"label": "Rib Knit", "roughness": 0.86, "sheen": 0.38, "relief": 0.92, "pitch_mm": 2.2, "alpha": False},
    "JERSEY_KNIT": {"label": "Jersey Knit", "roughness": 0.82, "sheen": 0.34, "relief": 0.65, "pitch_mm": 1.3, "alpha": False},
    "HOSIERY_SHEER": {"label": "Sheer Hosiery", "roughness": 0.52, "sheen": 0.55, "relief": 0.40, "pitch_mm": 0.55, "alpha": True},
    "LACE_FLORAL": {"label": "Floral Lace", "roughness": 0.68, "sheen": 0.36, "relief": 0.78, "pitch_mm": 4.5, "alpha": True},
    "WOOL_LOOPS": {"label": "Wool Loops", "roughness": 0.92, "sheen": 0.62, "relief": 1.05, "pitch_mm": 2.8, "alpha": False},
}

_RGBA = lambda default: array(number(0.0, 1.0), 4, 4, default)  # noqa: E731

_PIN_MEASURES_SCHEMA = nullable(obj({
    "height_cm": nullable(number(50.0, 260.0)),
    "shoulder_cm": nullable(number(15.0, 80.0)),
    "bust_cm": nullable(number(40.0, 170.0)),
    "waist_cm": nullable(number(30.0, 160.0)),
    "hip_cm": nullable(number(40.0, 180.0)),
    "thigh_cm": nullable(number(20.0, 110.0)),
    "calf_cm": nullable(number(15.0, 80.0)),
    "inseam_cm": nullable(number(25.0, 130.0)),
}))

CHAR_MEASURE_SCHEMA = obj({
    "armature": NULLABLE_POINTER,
    "space": enum(MEASURE_SPACES, "WORLD"),
    "facing_axis": enum(FACING_AXES, "AUTO"),
    "include_extremities": boolean(True),
    "include_cameras": boolean(True),
    "camera_lens_mm": number(18.0, 135.0, 50.0),
    "audit_pose_overlap": boolean(False),
    "include_csv": boolean(False),
    "include_cross_sections": boolean(False),
    "cross_section_rings": integer(12, 128, 48),
})

CHAR_PROPORTION_SCULPT_SCHEMA = obj({
    "armature": NULLABLE_POINTER,
    "height_cm": nullable(number(50.0, 260.0)),
    "shoulder_scale": number(0.60, 1.50, 1.0),
    "chest_scale": number(0.60, 1.50, 1.0),
    "waist_scale": number(0.60, 1.50, 1.0),
    "hip_scale": number(0.60, 1.50, 1.0),
    "torso_depth": number(0.65, 1.45, 1.0),
    "arm_thickness": number(0.60, 1.50, 1.0),
    "thigh_scale": number(0.60, 1.50, 1.0),
    "calf_scale": number(0.60, 1.50, 1.0),
    "leg_length_scale": number(0.75, 1.30, 1.0),
    "head_scale": number(0.70, 1.40, 1.0),
    "neck_thickness": number(0.65, 1.45, 1.0),
    "target_measures_cm": _PIN_MEASURES_SCHEMA,
    "pin_iterations": integer(1, 8, 4),
    "pin_damping": number(0.01, 2.0, 0.15),
    "symmetry_x": boolean(True),
    "write_as_shape_key": boolean(False),
    "shape_key_name": text(63, default="Angelo_Proportions"),
    "body_fat": number(-1.0, 1.0, 0.0),
    "cross_section_table_mm": array(CROSS_SECTION_ROW_SCHEMA, 0, MAX_CROSS_SECTION_ROWS, []),
    "cascade_garments": array(POINTER, 0, 16, []),
    "cascade_trims": array(POINTER, 0, 32, []),
    "cascade_hair": NULLABLE_POINTER,
    "hair_length_scale": number(0.35, 2.0, 1.0),
    "hair_hue_shift": number(-0.5, 0.5, 0.0),
    "skirt_length_scale": number(0.5, 1.6, 1.0),
    "garment_clearance_mm": number(1.0, 25.0, 3.0),
    "cascade_armature": boolean(False),
    "save_recipe": nullable(boolean(False)),
})

CHAR_EXTREMITY_DETAIL_SCHEMA = obj({
    "region": enum(EXTREMITY_REGIONS, "FEET"),
    "side": enum(EXTREMITY_SIDES, "BOTH"),
    "armature": NULLABLE_POINTER,
    "foot_length_scale": number(0.75, 1.30, 1.0),
    "foot_width_scale": number(0.75, 1.35, 1.0),
    "arch_lift": number(-1.0, 1.0, 0.0),
    "instep_fullness": number(-1.0, 1.0, 0.0),
    "heel_padding": number(-1.0, 1.0, 0.0),
    "toe_length_scale": number(0.75, 1.30, 1.0),
    "toe_fullness": number(-1.0, 1.0, 0.0),
    "plantar_load": number(0.0, 1.0, 0.0),
    "ground_z": nullable(number(-1000.0, 1000.0)),
    "grip": number(0.0, 1.0, 0.35),
    "toe_splay": number(0.0, 1.5, 0.0),
    "coupled_arch_flatten": number(0.0, 1.5, 0.0),
    "toe_groove_strength": number(0.0, 1.0, 0.0),
    "nail_bed_depth": number(0.0, 1.0, 0.0),
    "cuticle_ridge": number(0.0, 1.0, 0.0),
    "hand_palm_width": number(0.75, 1.35, 1.0),
    "finger_slenderness": number(-1.0, 1.0, 0.0),
    "write_as_shape_key": boolean(False),
    "shape_key_name": text(63, default="Angelo_Extremity"),
})

CHAR_SKIN_REDUCE_SCHEMA = obj({
    "armature": NULLABLE_POINTER,
    "max_influences": integer(1, 8, 4),
    "candidate_limit": integer(4, 24, 16),
    "pose_suite": enum(SKIN_POSE_SUITES, "AUTO_HUMANOID"),
    "pose_samples": integer(4, 32, 12),
    "fit_strength": number(0.0, 1.0, 0.85),
    "regularization": number(1e-4, 100.0, 0.5),
    "finger_weight_scale": number(1.0, 4.0, 2.0),
    "prune_threshold": number(0.0, 0.05, 1e-4),
    "only_over_limit": boolean(True),
})

GARMENT_TEXTILE_BAKE_SCHEMA = obj({
    "weave_type": enum(WEAVE_TYPES, "PLAIN_WEAVE"),
    "resolution": integer(128, 2048, 512),
    "base_color": _RGBA([0.76, 0.72, 0.68, 1.0]),
    "secondary_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "yarn_pitch_mm": nullable(number(0.15, 12.0)),
    "relief": nullable(number(0.0, 2.0)),
    "contrast": number(0.0, 1.0, 0.28),
    "roughness_base": nullable(number(0.06, 0.98)),
    "sheen": nullable(number(0.0, 1.0)),
    "normal_format": enum(NORMAL_FORMATS, "OPENGL"),
    "sheer_coverage": number(0.05, 1.0, 0.68),
    "sheer_clarity": number(0.0, 1.0, 0.55),
    "lace_density": number(0.10, 1.0, 0.55),
    "strain_reactive_sheer": boolean(False),
    "rest_mesh": NULLABLE_POINTER,
    "hem_stripes": integer(0, 6, 0),
    "hem_stripe_width_mm": number(1.0, 80.0, 8.0),
    "hem_stripe_offset_mm": number(0.0, 120.0, 18.0),
    "hem_stripe_color": _RGBA([0.95, 0.95, 0.96, 1.0]),
    "slot_index": integer(-1, 31, -1),
    "uv_scale": number(0.1, 100.0, 1.0),
    "export_dir": nullable(text(512)),
    "pack_orm": boolean(True),
    "seed": integer(0, 65535, 17),
})

GARMENT_FIT_MAP_SCHEMA = obj({
    "body_object": NULLABLE_POINTER,
    "rest_mesh": NULLABLE_POINTER,
    "inner_garments": array(POINTER, 0, 8, []),
    "mode": enum(FIT_MAP_MODES, "STRAIN"),
    "attribute_name": text(63, default=FIT_MAP_ATTR_DEFAULT),
    "contact_near_mm": number(0.5, 20.0, 5.0),
    "contact_far_mm": number(2.0, 50.0, 10.0),
    "apply_chord_clearance": boolean(False),
    "thickness_mm": number(0.1, 15.0, 1.2),
    "clearance_passes": integer(1, 5, 2),
})

CHAR_STUDIO_SCHEMAS = {
    "char_measure": CHAR_MEASURE_SCHEMA,
    "char_proportion_sculpt": CHAR_PROPORTION_SCULPT_SCHEMA,
    "char_extremity_detail": CHAR_EXTREMITY_DETAIL_SCHEMA,
    "char_skin_reduce": CHAR_SKIN_REDUCE_SCHEMA,
    "garment_textile_bake": GARMENT_TEXTILE_BAKE_SCHEMA,
    "garment_fit_map": GARMENT_FIT_MAP_SCHEMA,
}

CHAR_STUDIO_CREATE_KINDS = frozenset()
CHAR_STUDIO_SCENE_KINDS = frozenset()
CHAR_STUDIO_GEOMETRY_KEEPS = frozenset({
    "char_measure",
    "char_proportion_sculpt",
    "char_extremity_detail",
    "char_skin_reduce",
    "garment_textile_bake",
    "garment_fit_map",
})

CHAR_STUDIO_MUTATIONS = {
    "char_measure": (),
    "char_proportion_sculpt": ("object", "mesh"),
    "char_extremity_detail": ("object", "mesh"),
    "char_skin_reduce": ("object", "mesh", "vertex_groups"),
    "garment_textile_bake": ("object", "mesh", "materials"),
    "garment_fit_map": ("object", "mesh"),
}

CHAR_STUDIO_NOTES = {
    "char_measure": (
        "Read-only anthropometric tape survey (convex-hull height, shoulder, bust, waist, hip, limb girths), "
        "optional millimeter cross-section table (include_cross_sections=True), hand/foot extremity metrics, "
        "symmetry error, active char_recipe telemetry, and canonical angelo_view close-up camera presets."
    ),
    "char_proportion_sculpt": (
        "Smooth parametric body proportion sculpting with Woodbury/Gauss-Newton cm pinning, unified body_fat (-1..1), "
        "2D-art millimeter cross_section_table_mm fitting, immutable _Angelo_ParamBase rest key, and lockstep "
        "cascade_garments/cascade_trims/cascade_hair/skirt_length_scale/cascade_armature updates."
    ),
    "char_extremity_detail": (
        "Anatomical foot/hand detailing: normalized ankle-ball soft padding, arch lift, multi-chamber plantar "
        "ground squash + lateral bulge, interdigital toe-break grooves, and dorsal nail-bed seating."
    ),
    "char_skin_reduce": (
        "Exact combinatorial simplex-QP motion-fitted skin weight reduction (<=4 influences for Unity/VRChat/"
        "Roblox/glTF) optimizing against sampled rig poses with RMS pose-error proof vs naive truncation."
    ),
    "garment_textile_bake": (
        "Bake export-ready procedural textile PBR maps (Plain/Twill/Satin/Rib/Jersey/Sheer Hosiery/Floral Lace/"
        "Wool Loops) with tangent Normal, ORM, alpha opacity, AA striped hems, and strain-reactive sheer coverage."
    ),
    "garment_fit_map": (
        "Compute per-panel garment edge strain (%) and unsigned body proximity (0..1) into an Angelo_FitMap "
        "viewport heatmap color attribute with optional chord-compensated body/inner-layer clearance."
    ),
}


def char_studio_spec_rules():
    def _check_fit_map(result, _raw=None):
        params = result["parameters"]
        if float(params["contact_far_mm"]) <= float(params["contact_near_mm"]):
            raise ValueError("garment_fit_map requires contact_far_mm > contact_near_mm")
        body_ref = params.get("body_object")
        if body_ref and body_ref == result.get("target"):
            raise ValueError("garment_fit_map body_object cannot be the same object as target")
        mode = str(params.get("mode", "STRAIN")).upper()
        if (mode in ("CONTACT", "COMBINED") or params.get("apply_chord_clearance")) and not body_ref and not (params.get("inner_garments") or ()):
            raise ValueError("garment_fit_map CONTACT/COMBINED/clearance requires body_object (or inner_garments)")
        return result

    def _check_skin_reduce(result, _raw=None):
        params = result["parameters"]
        if int(params["candidate_limit"]) < int(params["max_influences"]):
            raise ValueError("char_skin_reduce requires candidate_limit >= max_influences")
        return result

    def _check_proportion_sculpt(result, _raw=None):
        p = result["parameters"]
        tgt = result.get("target")
        if str(p.get("shape_key_name") or "").strip() == "_Angelo_ParamBase":
            raise ValueError("shape_key_name '_Angelo_ParamBase' is reserved for Angelo's immutable coupled baseline")
        if p.get("cascade_armature") and not p.get("armature"):
            raise ValueError("char_proportion_sculpt with cascade_armature=True requires an explicit armature reference")
        if p.get("write_as_shape_key") and (p.get("cascade_garments") or p.get("cascade_trims") or p.get("cascade_hair") or p.get("cascade_armature")):
            raise ValueError("char_proportion_sculpt write_as_shape_key=True is body-only and cannot combine with destructive cascade_* options")
        g_set = {r for r in (p.get("cascade_garments") or ()) if isinstance(r, str) and r}
        t_set = {r for r in (p.get("cascade_trims") or ()) if isinstance(r, str) and r}
        h_ref = p.get("cascade_hair") if isinstance(p.get("cascade_hair"), str) and p.get("cascade_hair") else None
        if tgt and (tgt in g_set or tgt in t_set or tgt == h_ref):
            raise ValueError("char_proportion_sculpt cascade targets must be distinct from the host body target")
        if (g_set & t_set) or (h_ref and (h_ref in g_set or h_ref in t_set)):
            raise ValueError("char_proportion_sculpt cascade_garments, cascade_trims, and cascade_hair must be disjoint")
        return result

    return {
        "char_proportion_sculpt": _check_proportion_sculpt,
        "garment_fit_map": _check_fit_map,
        "char_skin_reduce": _check_skin_reduce,
    }


def char_studio_references(operation):
    p = operation.get("parameters") or {}
    refs = []
    for key in ("armature", "body_object", "rest_mesh", "cascade_hair"):
        val = p.get(key)
        if isinstance(val, str) and val:
            refs.append(val)
    for list_key in ("inner_garments", "cascade_garments", "cascade_trims"):
        for item in p.get(list_key) or ():
            if isinstance(item, str) and item:
                refs.append(item)
    return refs


def char_studio_written_extra(operation):
    if operation.get("kind") != "char_proportion_sculpt":
        return []
    p = operation.get("parameters") or {}
    out = []
    for list_key in ("cascade_garments", "cascade_trims"):
        for item in p.get(list_key) or ():
            if isinstance(item, str) and item:
                out.append(item)
    if isinstance(p.get("cascade_hair"), str) and p.get("cascade_hair"):
        out.append(p["cascade_hair"])
    if p.get("cascade_armature") and isinstance(p.get("armature"), str) and p.get("armature"):
        out.append(p["armature"])
    return out


def char_studio_work_counts(kind, params, base_counts):
    import math as _m

    v, e, f = int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
    if kind == "garment_textile_bake":
        res = max(128, min(2048, int(params.get("resolution", 512))))
        return max(v, (res * res) // 4), e, f
    if kind == "char_skin_reduce":
        cand = max(4, min(24, int(params.get("candidate_limit", 16))))
        k = max(1, min(4, int(params.get("max_influences", 4))))
        poses = max(4, min(32, int(params.get("pose_samples", 12))))
        subsets = _m.comb(cand, k)
        scale = max(1, (subsets * poses) // 256)
        return min(v * scale, 50_000_000), e, f
    if kind == "char_proportion_sculpt":
        n_pins = sum(1 for val in (params.get("target_measures_cm") or {}).values() if val is not None)
        iters = max(1, min(8, int(params.get("pin_iterations", 4)))) if n_pins else 1
        n_casc = 1 + len(params.get("cascade_garments") or ()) + len(params.get("cascade_trims") or ()) + (1 if params.get("cascade_hair") else 0)
        xs_mult = 2 if params.get("cross_section_table_mm") else 1
        return min(v * max(1, iters * (n_pins + 1)) * n_casc * xs_mult, 50_000_000), e, f
    if kind == "garment_fit_map" and params.get("apply_chord_clearance"):
        passes = max(1, min(5, int(params.get("clearance_passes", 2))))
        layers = 1 + len(params.get("inner_garments") or ())
        return v * passes * layers, e, f
    return v, e, f
