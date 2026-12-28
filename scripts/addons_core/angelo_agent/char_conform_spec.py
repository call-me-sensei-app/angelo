# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python frozen specs, schemas, and budgets for Character Conform (v2.5.0).

Imports NO ``bpy``, NO ``numpy``, and NO ``ui_text`` (model-facing contract) so bare system
``python3`` gates, cards, and action catalogs stay dependency-free.
"""

import math
import numbers
from types import MappingProxyType

from . import action_schema_types as _st

CONFORM_MODES = ("MESH_3D", "SILHOUETTE_2D", "HYBRID")
CONFORM_REGIONS = ("AUTO", "FULL_BODY", "HEAD", "BODY")
CONFORM_OPERATIONS = ("CONFORM", "INSPECT", "DETECT_LANDMARKS", "REPAIR_PROXY", "RESTORE")
PROJECTION_MODES = ("SOFT", "BALANCED", "TIGHT_SCULPT")
LOCK_REGIONS = ("FACE", "HANDS", "FEET", "EARS", "NECK_SEAM")
LOCK_BEHAVIORS = ("PRESERVE_SHAPE", "PIN_WORLD")
REF_IMAGE_VIEWS = ("front", "back", "left", "right", "top")

CONFORM_PROP = "angelo_char_conform_v1"
PIN_META_PROP = "angelo_conform_pins_v1"
BACKUP_SHAPE_KEY = "Angelo_PreConform"
CONFORM_SHAPE_KEY = "Angelo_Conform"

MAX_LANDMARK_PAIRS = 64
MAX_ATTACHMENTS = 32
MAX_CASCADE_GARMENTS = 16
LANDMARK_WEIGHT_MIN = 0.05
LANDMARK_WEIGHT_MAX = 10.0

STIFFNESS_PRESETS = MappingProxyType({
    "SOFT": 0.5,
    "BALANCED": 1.0,
    "FIRM": 2.0,
})
PROJECTION_STIFFNESS = MappingProxyType({
    "SOFT": 1.6,
    "BALANCED": 1.0,
    "TIGHT_SCULPT": 0.45,
})

CHAR_CONFORM_SCHEMAS = MappingProxyType({
    "character_conform": _st.obj({
        "operation": _st.enum(CONFORM_OPERATIONS, "CONFORM"),
        "mode": _st.enum(CONFORM_MODES, "MESH_3D"),
        "region": _st.enum(CONFORM_REGIONS, "AUTO"),
        "target_mesh": _st.NULLABLE_POINTER,
        "armature": _st.NULLABLE_POINTER,
        "reference_images": _st.nullable(_st.obj({view: _st.nullable(_st.text(512)) for view in REF_IMAGE_VIEWS})),
        "landmark_pairs": _st.array(
            _st.obj(
                {
                    "name": _st.text(64),
                    "source": _st.array(_st.number(-1000.0, 1000.0), 3, 3),
                    "target": _st.array(_st.number(-1000.0, 1000.0), 3, 3),
                    "weight": _st.number(LANDMARK_WEIGHT_MIN, LANDMARK_WEIGHT_MAX, 1.0),
                },
                ["name", "source", "target"],
            ),
            0,
            MAX_LANDMARK_PAIRS,
            [],
        ),
        "match_by_uv": _st.boolean(False),
        "symmetry_x": _st.boolean(True),
        "preserve_loops": _st.boolean(True),
        "rig_fit": _st.boolean(True),
        "transfer_shape_keys": _st.boolean(True),
        "attachments": dict(_st.array(_st.POINTER, 0, MAX_ATTACHMENTS, []), uniqueItems=True),
        "cascade_garments": dict(_st.array(_st.POINTER, 0, MAX_CASCADE_GARMENTS, []), uniqueItems=True),
        "projection_mode": _st.enum(PROJECTION_MODES, "BALANCED"),
        "detail_projection": _st.nullable(_st.number(0.0, 1.0)),
        "lock_vertex_group": _st.nullable(_st.text(64)),
        "lock_regions": dict(_st.array(_st.enum(LOCK_REGIONS), 0, len(LOCK_REGIONS), []), uniqueItems=True),
        "lock_behavior": _st.enum(LOCK_BEHAVIORS, "PRESERVE_SHAPE"),
        "write_heatmap": _st.boolean(True),
        "stiffness": _st.number(0.1, 5.0, 1.0),
        "iterations": _st.integer(1, 8, 4),
        "write_as_shape_key": _st.boolean(False),
        "guard_broken_topology": _st.boolean(True),
    }),
})

CHAR_CONFORM_KINDS = frozenset(CHAR_CONFORM_SCHEMAS)

CHAR_CONFORM_MUTATIONS = MappingProxyType({
    "character_conform": ("object", "mesh", "armature"),
})

CHAR_CONFORM_NOTES = MappingProxyType({
    "character_conform": (
        "character_conform: offline deterministic geometry solver (zero AI required) that conforms a character "
        "mesh (HEAD, BODY, FULL_BODY, or AUTO) to a target_mesh (MESH_3D, invariant to arbitrary horizontal "
        "facing yaw and scale), orthographic turnaround reference_images (SILHOUETTE_2D), or both (HYBRID), "
        "preserving source topology, UVs, and eye/lip/neck loops. Supports projection_mode "
        "(SOFT/BALANCED/TIGHT_SCULPT), detail_projection, anatomical lock_regions "
        "(FACE/HANDS/FEET/EARS/NECK_SEAM) or lock_vertex_group with PRESERVE_SHAPE/PIN_WORLD lock_behavior, "
        "match_by_uv, landmark_pairs, symmetry_x, shape-key delta transfer, explicit armature refit, "
        "multi-island rigid/soft attachments, cascade_garments, error heatmap attributes (write_heatmap), and "
        "Angelo_PreConform backup or Angelo_Conform shape key. End-to-end character workflow from 2D concept "
        "or 3D proxy: optionally generate a multi-view 3D proxy in Media Studio, run character_conform "
        "(MESH_3D or HYBRID; use lock_regions=['HANDS'] if proxy hands are noisy/webbed), bake target PBR maps "
        "(Base Color, 16-bit Normal, Roughness) onto the conformed base UVs with BAKE_MAPS high-to-low, then "
        "optionally add 52 ARKit blendshapes (Face Expressions) and movable surface markings (Decals). "
        "INSPECT reports per-region surface and silhouette errors; DETECT_LANDMARKS returns source and optional "
        "target anchors; RESTORE reverses conform on mesh, shape keys, attachments, and armature."
    ),
})


def _finite_vec3(value, label):
    if isinstance(value, (str, bytes, dict)) or not hasattr(value, "__len__"):
        raise ValueError(f"{label} must be a 3-element numeric vector")
    try:
        items = list(value)
    except TypeError as exc:
        raise ValueError(f"{label} must be a 3-element numeric vector") from exc
    if len(items) != 3:
        raise ValueError(f"{label} must be a 3-element numeric vector")
    coords = []
    for coord in items:
        if isinstance(coord, bool) or not isinstance(coord, numbers.Real):
            raise ValueError(f"{label} coordinates must be numbers")
        fval = float(coord)
        if not math.isfinite(fval):
            raise ValueError(f"{label} coordinates must be finite")
        coords.append(fval)
    return coords


def validate_landmark_pairs(pairs):
    """Validate and normalize custom landmark correspondence pairs."""
    if pairs is None:
        return []
    if not isinstance(pairs, (list, tuple)):
        raise ValueError("landmark_pairs must be a sequence of correspondence dicts")
    if len(pairs) > MAX_LANDMARK_PAIRS:
        raise ValueError(f"landmark_pairs accepts at most {MAX_LANDMARK_PAIRS} entries")
    normalized = []
    for idx, item in enumerate(pairs):
        if not isinstance(item, dict):
            raise ValueError(f"landmark_pairs[{idx}] must be an object")
        name = str(item.get("name") or "").strip()
        if not name or len(name) > 64:
            raise ValueError(f"landmark_pairs[{idx}].name must be 1..64 non-blank characters")
        src = _finite_vec3(item.get("source"), f"landmark_pairs[{idx}].source")
        tgt = _finite_vec3(item.get("target"), f"landmark_pairs[{idx}].target")
        raw_w = item.get("weight", 1.0)
        if isinstance(raw_w, bool) or not isinstance(raw_w, numbers.Real):
            raise ValueError(f"landmark_pairs[{idx}].weight must be a number")
        weight = float(raw_w)
        if not math.isfinite(weight) or not (LANDMARK_WEIGHT_MIN <= weight <= LANDMARK_WEIGHT_MAX):
            raise ValueError(
                f"landmark_pairs[{idx}].weight must be finite in "
                f"[{LANDMARK_WEIGHT_MIN:g}, {LANDMARK_WEIGHT_MAX:g}]"
            )
        normalized.append({
            "name": name,
            "source": src,
            "target": tgt,
            "weight": weight,
        })
    return normalized


def canonical_character_conform(result, _raw=None):
    """Cross-field canonical validation for ``character_conform`` operations."""
    params = result["parameters"]
    target = result["target"]
    op_mode = params["operation"]
    mode = params["mode"]

    params["landmark_pairs"] = validate_landmark_pairs(params.get("landmark_pairs") or ())

    tgt_mesh = params.get("target_mesh")
    if tgt_mesh is not None and tgt_mesh == target:
        raise ValueError("character_conform target_mesh must differ from target mesh")

    arm_ref = params.get("armature")
    if arm_ref is not None and (arm_ref == target or (tgt_mesh is not None and arm_ref == tgt_mesh)):
        raise ValueError("character_conform armature must differ from target and target_mesh")

    lock_vg = params.get("lock_vertex_group")
    if lock_vg is not None and not str(lock_vg).strip():
        raise ValueError("character_conform lock_vertex_group cannot be blank")

    if op_mode == "CONFORM" and mode in ("MESH_3D", "HYBRID") and tgt_mesh is None:
        raise ValueError(f"character_conform {mode} CONFORM requires target_mesh")

    if params.get("match_by_uv") and mode == "SILHOUETTE_2D":
        raise ValueError("character_conform match_by_uv requires MESH_3D or HYBRID mode")

    ref_images = params.get("reference_images")
    if ref_images is not None:
        if not isinstance(ref_images, dict):
            raise ValueError("character_conform reference_images must be a view-to-path mapping")
        has_path = False
        for view, path_val in ref_images.items():
            if view not in REF_IMAGE_VIEWS:
                raise ValueError(f"character_conform reference_images has unsupported view {view!r}")
            if path_val is not None:
                cleaned = str(path_val).strip()
                if not cleaned:
                    raise ValueError(f"character_conform reference_images.{view} cannot be blank")
                has_path = True
        if not has_path:
            raise ValueError("character_conform reference_images must specify at least one view path")

    attachments = list(params.get("attachments") or ())
    garments = list(params.get("cascade_garments") or ())
    for label, refs in (("attachments", attachments), ("cascade_garments", garments)):
        for ref in refs:
            if ref == target or (tgt_mesh is not None and ref == tgt_mesh):
                raise ValueError(f"character_conform {label} must differ from target and target_mesh")
    if set(attachments) & set(garments):
        raise ValueError("character_conform attachments and cascade_garments must be disjoint")


def char_conform_spec_rules():
    return {"character_conform": canonical_character_conform}


def char_conform_references(operation):
    if operation.get("kind") not in CHAR_CONFORM_KINDS:
        return []
    params = operation.get("parameters") or {}
    refs = []
    if params.get("target_mesh") is not None:
        refs.append(params["target_mesh"])
    if params.get("armature") is not None:
        refs.append(params["armature"])
    refs.extend(params.get("attachments") or ())
    refs.extend(params.get("cascade_garments") or ())
    return list(dict.fromkeys(refs))


def char_conform_written_extra(operation):
    if operation.get("kind") not in CHAR_CONFORM_KINDS:
        return []
    params = operation.get("parameters") or {}
    op_mode = str(params.get("operation", "CONFORM")).upper()
    if op_mode == "RESTORE":
        extra = []
        if params.get("armature") is not None:
            extra.append(params["armature"])
        extra.extend(params.get("attachments") or ())
        return list(dict.fromkeys(extra))
    if op_mode != "CONFORM":
        return []
    extra = []
    if not params.get("write_as_shape_key", False):
        if params.get("rig_fit", True) and params.get("armature") is not None:
            extra.append(params["armature"])
        extra.extend(params.get("attachments") or ())
        extra.extend(params.get("cascade_garments") or ())
    return list(dict.fromkeys(extra))


def char_conform_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind not in CHAR_CONFORM_KINDS:
        return v, e, f
    if params.get("operation", "CONFORM") != "CONFORM":
        return v, e, f
    iters = max(1, min(8, int(params.get("iterations", 4))))
    mode_mult = 2 if params.get("mode") == "HYBRID" else 1
    extra_objs = len(params.get("attachments") or ()) + len(params.get("cascade_garments") or ())
    mult = max(1, (1 + (iters // 2)) * mode_mult + extra_objs)
    return v * mult, e * mult, f * mult
