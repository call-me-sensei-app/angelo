# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed contract for Angelo v3.3.0 Relightable Portrait Skin & Iris PBR Projection (NO_NUMPY_OK)."""

from .action_schema_types import (
    NULLABLE_POINTER,
    array,
    boolean,
    integer,
    nullable,
    number,
    obj,
    text,
)

CHAR_PORTRAIT_SKIN_BAKE_SCHEMA = obj({
    "photo_path": text(512),
    "side_photo_path": nullable(text(512)),
    "landmarks_2d": nullable(array(array(number(0.0, 1.0), 2, 2), 4, 16)),
    "landmarks_3d": nullable(array(array(number(-1e3, 1e3), 3, 3), 4, 16)),
    "resolution": integer(256, 2048, 1024),
    "delight_strength": number(0.0, 1.0, 0.80),
    "specular_removal": number(0.0, 1.0, 0.85),
    "pore_strength": number(0.0, 2.0, 0.65),
    "skin_roughness": number(0.30, 0.85, 0.48),
    "lip_roughness": number(0.15, 0.70, 0.34),
    "extract_iris": boolean(True),
    "iris_mesh": NULLABLE_POINTER,
    "max_reproj_error_px": number(2.0, 80.0, 28.0),
    "material_name": nullable(text(63)),
    "seed": integer(0, 100000, 19),
}, required=("photo_path",))

CHAR_PORTRAIT_SCHEMAS = {"char_portrait_skin_bake": CHAR_PORTRAIT_SKIN_BAKE_SCHEMA}
CHAR_PORTRAIT_SCENE_KINDS = frozenset()
CHAR_PORTRAIT_CREATE_KINDS = frozenset()
CHAR_PORTRAIT_GEOMETRY_KEEPS = frozenset({"char_portrait_skin_bake"})
CHAR_PORTRAIT_MUTATIONS = {"char_portrait_skin_bake": ("object", "mesh", "materials")}
CHAR_PORTRAIT_NOTES = {
    "char_portrait_skin_bake": (
        "Projects a portrait photo onto a UV-mapped character head via focal-regularized PnP camera "
        "alignment, feature-masked delighting, z-buffered sagittal seam blending, UV-metric Langer/pore "
        "micro-normals, vermilion lip roughness, and polar de-glared iris extraction."
    ),
}


def char_portrait_spec_rules():
    def _check_portrait(result, _raw=None):
        p = result["parameters"]
        if not str(p.get("photo_path") or "").strip():
            raise ValueError("char_portrait_skin_bake requires non-empty photo_path")
        if p.get("side_photo_path") is not None and str(p.get("side_photo_path") or "").strip():
            raise ValueError("char_portrait_skin_bake side_photo_path multi-view fusion is not supported in v3.3.0; omit side_photo_path")
        l2, l3 = p.get("landmarks_2d"), p.get("landmarks_3d")
        if l2 is not None and l3 is not None and len(l2) != len(l3):
            raise ValueError("char_portrait_skin_bake landmarks_2d and landmarks_3d must have equal length")
        return result

    return {"char_portrait_skin_bake": _check_portrait}


def char_portrait_references(operation):
    p = operation.get("parameters") or {}
    val = p.get("iris_mesh")
    return [val] if isinstance(val, str) and val else []


def char_portrait_written_extra(operation):
    p = operation.get("parameters") or {}
    if not bool(p.get("extract_iris", True)):
        return []
    val = p.get("iris_mesh")
    return [val] if isinstance(val, str) and val else []
