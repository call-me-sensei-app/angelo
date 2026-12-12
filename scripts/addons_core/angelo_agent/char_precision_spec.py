# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python specs, schemas, and budgets for the Character Modeling Precision Pack (Lane L3).

Imports NO ``bpy`` and NO ``numpy`` so bare system ``python3`` gates, cards, and action catalogs
stay dependency-free.
"""

from .action_schema_types import (
    INDICES,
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
    vector,
)
from .ui_text import n_

RBF_KERNELS = ("GAUSSIAN", "MULTIQUADRIC", "INVERSE_MULTIQUADRIC")
RBF_META_PROP = "angelo_pose_rbf_table"
REF_VIEWS = ("FRONT", "BACK", "LEFT", "RIGHT", "TOP")
HAIR_LAYER_NAMES = ("UNDER", "INNER", "MID", "OUTER", "ACCENT")
HAIR_LAYER_LABELS = (
    ("UNDER", n_("Layer 1: Under")),
    ("INNER", n_("Layer 2: Inner")),
    ("MID", n_("Layer 3: Mid")),
    ("OUTER", n_("Layer 4: Outer")),
    ("ACCENT", n_("Layer 5: Accent")),
)

MESH_SET_FLOW_SCHEMA = obj({
    "edge_indices": dict(INDICES, minItems=0, default=[]),
    "strength": number(0.0, 1.5, 1.0),
    "iterations": integer(1, 8, 2),
    "preserve_boundaries": boolean(True),
    "respect_symmetry": boolean(False),
})

MESH_SMART_EXTRUDE_SCHEMA = obj({
    "face_indices": dict(INDICES, minItems=0, default=[]),
    "distance": number(-10.0, 10.0, 0.05),
    "direction": nullable(vector(limit=10.0)),
    "merge_threshold_mm": number(0.05, 50.0, 1.0),
    "dissolve_coplanar": boolean(True),
})

POSE_RBF_CORRECTIVE_SCHEMA = obj({
    "armature": NULLABLE_POINTER,
    "bone_name": text(64),
    "shape_key_name": text(64, default="Corr_Pose_RBF"),
    "kernel": enum(RBF_KERNELS, "GAUSSIAN"),
    "radius_deg": number(5.0, 180.0, 45.0),
    "source": NULLABLE_POINTER,
    "mirror_x": boolean(False),
    "mirror_bone_name": nullable(text(64)),
    "mirror_key_name": nullable(text(64)),
    "apply_drivers": boolean(True),
}, ["bone_name"])

REF_BOARD_AUDIT_SCHEMA = obj({
    "reference": NULLABLE_POINTER,
    "views": dict(array(enum(REF_VIEWS), 1, 5, list(REF_VIEWS)), uniqueItems=True),
    "resolution": integer(64, 512, 160),
    "iou_min": number(0.1, 1.0, 0.85),
    "p95_mm_max": number(0.5, 100.0, 12.0),
    "tri_budget": integer(100, 200000, 25000),
    "install_overlay": boolean(False),
})

CHAR_PRECISION_SCHEMAS = {
    "mesh_set_flow": MESH_SET_FLOW_SCHEMA,
    "mesh_smart_extrude": MESH_SMART_EXTRUDE_SCHEMA,
    "pose_rbf_corrective": POSE_RBF_CORRECTIVE_SCHEMA,
    "ref_board_audit": REF_BOARD_AUDIT_SCHEMA,
}

CHAR_PRECISION_KINDS = frozenset(CHAR_PRECISION_SCHEMAS)
CHAR_PRECISION_INDEXED_KINDS = frozenset({"mesh_set_flow", "mesh_smart_extrude"})
CHAR_PRECISION_TOPOLOGY_KINDS = frozenset({"mesh_smart_extrude"})

CHAR_PRECISION_MUTATIONS = {
    "mesh_set_flow": ("object", "mesh"),
    "mesh_smart_extrude": ("object", "mesh"),
    "pose_rbf_corrective": ("object", "mesh"),
    "ref_board_audit": ("object",),
}

CHAR_PRECISION_NOTES = {
    "mesh_set_flow": (
        "mesh_set_flow: fits selected or indexed edge loops smoothly onto surrounding cross-ring centripetal "
        "Catmull-Rom cubic curvature without flattening silhouettes or shrinking volume."
    ),
    "mesh_smart_extrude": (
        "mesh_smart_extrude: push-pull face extrusion with automatic side-wall merging, internal-face removal, "
        "coplanar dissolve, and manifold welding."
    ),
    "pose_rbf_corrective": (
        "pose_rbf_corrective: pass a posed sculpt with matching vertex order as source to capture its changes "
        "through the active armature, including Preserve Volume. Drives the key from the pose and can mirror L/R."
    ),
    "ref_board_audit": (
        "ref_board_audit: scores a character mesh across up to 5 orthographic views (front/back/left/right/top) "
        "for silhouette IoU, mean/p95/max mm outline error, 3D IN/OUT gap markers, and triangle/budget compliance."
    ),
}


def canonical_mesh_smart_extrude(result, _raw=None):
    params = result["parameters"]
    if abs(float(params["distance"])) < 1e-6:
        raise ValueError("mesh_smart_extrude requires a nonzero distance")
    direction = params.get("direction")
    if direction is not None and sum(float(c) * float(c) for c in direction) < 1e-10:
        raise ValueError("mesh_smart_extrude direction must be nonzero when set")


def canonical_pose_rbf_corrective(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if not str(params["bone_name"]).strip():
        raise ValueError("pose_rbf_corrective requires a non-empty bone_name")
    if params["armature"] is not None and params["armature"] == target:
        raise ValueError("pose_rbf_corrective armature must differ from target mesh")
    if params["source"] is not None and params["source"] == target:
        raise ValueError("pose_rbf_corrective source must differ from target mesh")


def canonical_ref_board_audit(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if params["reference"] is not None and params["reference"] == target:
        raise ValueError("ref_board_audit reference must differ from target mesh")


def char_precision_spec_rules():
    return {
        "mesh_smart_extrude": canonical_mesh_smart_extrude,
        "pose_rbf_corrective": canonical_pose_rbf_corrective,
        "ref_board_audit": canonical_ref_board_audit,
    }


def char_precision_references(operation):
    kind, params = operation["kind"], operation["parameters"]
    if kind not in CHAR_PRECISION_KINDS:
        return []
    refs = []
    if kind == "pose_rbf_corrective":
        for k in ("armature", "source"):
            if params.get(k) is not None:
                refs.append(params[k])
    elif kind == "ref_board_audit":
        if params.get("reference") is not None:
            refs.append(params["reference"])
    return refs


def char_precision_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind == "mesh_smart_extrude":
        growth = max(4, e)
        return v + growth, e + growth * 2, f + growth
    return v, e, f
