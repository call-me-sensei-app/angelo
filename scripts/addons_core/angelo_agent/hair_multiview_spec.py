# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed scene-program schemas for Angelo v4.0.0 Multi-View Hair Trace & Turnaround Compare (NO_NUMPY_OK)."""

from .action_schema_types import (
    ALIAS,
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
from .hair_sculpt_spec import HAIR_PROFILES

CORRESPONDENCE_MODES = ("AUTO", "EPIPOLAR_Y", "ARC_LENGTH")
COORD_SPACES = ("AUTO", "PIXELS", "NORMALIZED")
TURNAROUND_RENDER_MODES = ("FAST_CLAY", "OUTLINE_DIFF", "SEMANTIC_DIFF", "CYCLES")
TURNAROUND_LAYOUTS = ("BOTH", "PER_ANGLE", "CONTACT_SHEET")

_POINT_2D = array(number(-16384.0, 16384.0), 2, 2)
_TRACE_SCHEMA = obj({
    "view": text(32, default="FRONT"),
    "camera": NULLABLE_POINTER,
    "center_px": array(_POINT_2D, 0, 128, []),
    "left_px": array(_POINT_2D, 0, 128, []),
    "right_px": array(_POINT_2D, 0, 128, []),
    "widths_px": array(number(0.0, 4096.0), 0, 64, []),
    "mask_png": nullable(text(512)),
    "img_w": nullable(integer(16, 8192)),
    "img_h": nullable(integer(16, 8192)),
    "coord_space": enum(COORD_SPACES, "AUTO"),
    "weight": number(0.05, 10.0, 1.0),
    "t_range": array(number(0.0, 1.0), 2, 2, [0.0, 1.0]),
})

HAIR_MULTIVIEW_TRACE_SCHEMA = obj({
    "traces": array(_TRACE_SCHEMA, 2, 8),
    "head_object": NULLABLE_POINTER,
    "scalp_object": NULLABLE_POINTER,
    "collision_objects": array(POINTER, 0, 16, []),
    "correspondence": enum(CORRESPONDENCE_MODES, "AUTO"),
    "samples_v": integer(4, 64, 18),
    "cross_sections": integer(3, 5, 3),
    "profile": enum(HAIR_PROFILES, "FLAT_RIBBON"),
    "extrude_thickness": number(0.0, 0.25, 0.0),
    "widths_mm": array(number(0.0, 250.0), 0, 32, []),
    "default_width_mm": number(2.0, 120.0, 22.0),
    "twists_deg": array(number(-360.0, 360.0), 0, 32, []),
    "arch_ratio": number(-0.5, 0.5, 0.10),
    "tip_collapse": boolean(True),
    "tip_bias": number(0.0, 0.85, 0.25),
    "curvature_adapt": number(0.0, 1.0, 0.25),
    "smooth_passes": integer(0, 12, 2),
    "max_turn_deg": number(0.0, 80.0, 28.0),
    "clearance_mm": number(0.0, 25.0, 2.0),
    "ortho_scale": nullable(number(0.05, 10.0)),
    "mirror_x": boolean(False),
    "layer_name": nullable(text(64)),
    "name": text(64, default="StylizedHairRibbon"),
    "alias": ALIAS,
}, required=("traces",))

_REF_ENTRY_SCHEMA = obj({
    "angle": text(32),
    "image_path": text(512),
}, required=("angle", "image_path"))

_CROP_ENTRY_SCHEMA = obj({
    "angle": text(32),
    "rect": array(number(0.0, 16384.0), 4, 4),
}, required=("angle", "rect"))

HAIR_TURNAROUND_COMPARE_SCHEMA = obj({
    "target_objects": array(POINTER, 0, 64, []),
    "context_objects": array(POINTER, 0, 32, []),
    "angles": array(text(32), 0, 12, []),
    "reference_images": array(_REF_ENTRY_SCHEMA, 0, 12, []),
    "sheet_image": nullable(text(512)),
    "sheet_angles": array(text(32), 0, 12, []),
    "sheet_crops": array(_CROP_ENTRY_SCHEMA, 0, 12, []),
    "render_mode": enum(TURNAROUND_RENDER_MODES, "FAST_CLAY"),
    "layout": enum(TURNAROUND_LAYOUTS, "BOTH"),
    "resolution": integer(128, 1024, 384),
    "cycles_samples": integer(4, 128, 16),
    "padding_ratio": number(0.02, 0.50, 0.14),
    "output_dir": nullable(text(512)),
    "prefix": text(64, default="turnaround"),
})

HAIR_MULTIVIEW_SCHEMAS = {
    "hair_multiview_trace": HAIR_MULTIVIEW_TRACE_SCHEMA,
    "hair_turnaround_compare": HAIR_TURNAROUND_COMPARE_SCHEMA,
}

HAIR_MULTIVIEW_CREATE_KINDS = frozenset({"hair_multiview_trace"})
HAIR_MULTIVIEW_CREATES = {
    "hair_multiview_trace": ["object", "mesh"],
}
HAIR_MULTIVIEW_SCENE_KINDS = frozenset({"hair_turnaround_compare"})

HAIR_MULTIVIEW_MUTATIONS = {
    "hair_multiview_trace": ("object", "mesh"),
    "hair_turnaround_compare": (),
}

HAIR_MULTIVIEW_GEOMETRY_KEEPS = frozenset({"hair_multiview_trace"})

HAIR_MULTIVIEW_NOTES = {
    "hair_multiview_trace": (
        "hair_multiview_trace: traces one hair lock across 2-8 reference drawings/turnaround cameras "
        "(weighted least-squares Huber ray triangulation, partial-visibility t_range support, "
        "de-foreshortened ribbon width recovery) to build one clean root-to-tip ribbon mesh "
        "(open quad strip when extrude_thickness=0 or watertight lock when >0) with per-view reprojection metrics."
    ),
    "hair_turnaround_compare": (
        "hair_turnaround_compare: standalone read-only side-by-side turnaround comparison at each angle "
        "(FRONT, FRONT_LEFT, LEFT, BACK_LEFT, BACK, BACK_RIGHT, RIGHT, FRONT_RIGHT, TOP, or custom yaw). "
        "Supports per-angle reference images, auto-cropped turnaround sheets, or scene Angelo_Ref_* planes; "
        "reports per-angle silhouette IoU/mm errors and writes side-by-side PNGs + contact sheet on APPLY."
    ),
}


def hair_multiview_spec_rules():
    from .hair_multiview_math import normalize_angle_id

    def _canon_trace(result, _raw):
        p = result["parameters"]
        traces = p.get("traces") or []
        if len(traces) < 2:
            raise ValueError("hair_multiview_trace requires at least 2 view traces")
        for idx, tr in enumerate(traces):
            has_ctr = len(tr.get("center_px") or ()) >= 2
            has_rails = len(tr.get("left_px") or ()) >= 2 and len(tr.get("right_px") or ()) >= 2
            has_mask = bool(str(tr.get("mask_png") or "").strip())
            if not (has_ctr or has_rails or has_mask):
                raise ValueError(
                    f"hair_multiview_trace traces[{idx}] requires >=2 center_px, >=2 left_px & right_px, or mask_png"
                )
            t0, t1 = tr.get("t_range") or [0.0, 1.0]
            if not (0.0 <= float(t0) < float(t1) <= 1.0):
                raise ValueError(f"hair_multiview_trace traces[{idx}].t_range must satisfy 0 <= t0 < t1 <= 1")
            if not tr.get("camera"):
                normalize_angle_id(tr.get("view", "FRONT"))
        if int(p.get("cross_sections", 3)) not in (3, 5):
            raise ValueError("hair_multiview_trace cross_sections must be 3 or 5")

    def _canon_compare(result, _raw):
        p = result["parameters"]
        seen = []
        for ang in p.get("angles") or ():
            cid = normalize_angle_id(ang)[0]
            if cid not in seen:
                seen.append(cid)
        if p.get("angles"):
            p["angles"] = seen
        for item in p.get("reference_images") or ():
            normalize_angle_id(item.get("angle"))
        for ang in p.get("sheet_angles") or ():
            normalize_angle_id(ang)
        for item in p.get("sheet_crops") or ():
            normalize_angle_id(item.get("angle"))

    return {
        "hair_multiview_trace": _canon_trace,
        "hair_turnaround_compare": _canon_compare,
    }


def hair_multiview_references(operation):
    kind = operation.get("kind")
    p = operation.get("parameters") or {}
    refs = []
    if kind == "hair_multiview_trace":
        for k in ("head_object", "scalp_object"):
            v = p.get(k)
            if isinstance(v, str) and v.strip():
                refs.append(v)
        refs.extend(v for v in (p.get("collision_objects") or ()) if isinstance(v, str) and v.strip())
        for tr in p.get("traces") or ():
            cam = tr.get("camera")
            if isinstance(cam, str) and cam.strip():
                refs.append(cam)
    elif kind == "hair_turnaround_compare":
        refs.extend(v for v in (p.get("target_objects") or ()) if isinstance(v, str) and v.strip())
        refs.extend(v for v in (p.get("context_objects") or ()) if isinstance(v, str) and v.strip())
    return refs


def hair_multiview_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind == "hair_multiview_trace":
        sv = int(params.get("samples_v", 18))
        nu = int(params.get("cross_sections", 3))
        mult = 2 if params.get("mirror_x") else 1
        if float(params.get("extrude_thickness", 0.0)) > 1e-6:
            faces = (2 * (nu - 1) * (sv - 1) + 2 * (sv - 1) + 2 * (nu - 1)) * mult
            verts = (2 * nu * sv) * mult
            return verts, faces * 2, faces
        faces = (nu - 1) * (sv - 1) * mult
        return nu * sv * mult, faces * 2 + (nu + sv) * mult, faces
    return v, e, f
