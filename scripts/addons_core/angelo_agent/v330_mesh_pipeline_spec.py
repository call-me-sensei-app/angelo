# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 Wave 2C Mesh Pipeline & Animation specs (pure Python, NO_NUMPY_OK).

Defines 4 managed pipeline verbs:
- ``mesh_loop_cut``: pure-BMesh quad edge-ring subdivision + loop slide + Selector v2 handles
- ``mesh_remesh``: bounded VOXEL (OpenVDB) and QUADRIFLOW remeshing
- ``shape_key_edit``: ADD/REMOVE/RENAME/SET_VALUE/SET_RANGE/SET_DELTAS/MIRROR/MIX_FROM_SHAPE
- ``fcurve_edit``: Blender 5.3 Action channelbag interpolation/handles/extrapolation/fmodifiers/clean

Also provides pure-Python validation & reference extraction helpers for widened
ARRAY, BOOLEAN, BEVEL, and DISPLACE typed modifiers so ``action_catalog.py`` stays <= 500 lines.
"""

import copy
import math

from .action_properties import SCALAR_VALUE
from .action_schema_types import (
    INDICES, MAX_FACES, MAX_OPERATIONS, MAX_VERTICES,
    array, boolean, enum, integer, nullable, number, obj, text, vector,
)
from .action_selectors_v2 import VERTEX_SELECTOR, validate_selector_v2, validate_vertex_selector
from .generic_settings import screen_settings
from .v330_selector_handles_spec import (
    EXPECT_COUNT_SCHEMA, OPTIONAL_SELECTOR_V2, OUT_SCHEMA,
    normalize_expect_count, validate_out_spec,
)

REMESH_MODES = ("VOXEL", "QUADRIFLOW", "RETOPOLOGY")
SHAPE_KEY_OPS = ("ADD", "REMOVE", "RENAME", "SET_VALUE", "SET_RANGE", "SET_DELTAS", "MIRROR", "MIX_FROM_SHAPE")
SHAPE_DELTA_MODES = ("ADD", "SET")
FCURVE_OPS = ("SET_INTERPOLATION", "SET_HANDLES", "SET_EXTRAPOLATION", "ADD_FMODIFIER", "REMOVE_FMODIFIER", "CLEAN")
INTERP_TYPES = (
    "CONSTANT", "LINEAR", "BEZIER", "SINE", "QUAD", "CUBIC", "QUART", "QUINT",
    "EXPO", "CIRC", "BACK", "BOUNCE", "ELASTIC",
)
EASING_TYPES = ("AUTO", "EASE_IN", "EASE_OUT", "EASE_IN_OUT")
HANDLE_TYPES = ("FREE", "VECTOR", "ALIGNED", "AUTO", "AUTO_CLAMPED")
EXTRAPOLATION_TYPES = ("CONSTANT", "LINEAR")
FMODIFIER_TYPES = ("CYCLES", "NOISE", "LIMITS", "GENERATOR", "STEPPED")

MAX_SHAPE_DELTAS = 8192
_DELTA_ROW = array(number(-100000.0, 100000.0), 4, 4)
_HANDLE_OFFSET = array(number(-100000.0, 100000.0), 2, 2)
_FMOD_SETTINGS = {
    "type": "object", "properties": {}, "additionalProperties": SCALAR_VALUE,
    "maxProperties": 32, "default": {},
}
_FORBIDDEN_PATH_TOKENS = ("filepath", "file_path", "drivers", "bl_rna", "__")

MESH_LOOP_CUT_SCHEMA = obj({
    "edge_indices": dict(INDICES, minItems=0, default=[]),
    "selector": OPTIONAL_SELECTOR_V2,
    "expand_ring": boolean(True),
    "cuts": integer(1, 32, 1),
    "smoothness": number(0.0, 1.0, 0.0),
    "offset": number(-1.0, 1.0, 0.0),
    "expect_count": EXPECT_COUNT_SCHEMA,
    "out": OUT_SCHEMA,
    "index_scope": enum(["INITIAL", "CURRENT"], "INITIAL"),
    "topology_step": integer(0, MAX_OPERATIONS, 0),
})

MESH_REMESH_SCHEMA = obj({
    "mode": enum(REMESH_MODES, "VOXEL"),
    "voxel_size": number(0.0001, 10.0, 0.05),
    "adaptivity": number(0.0, 1.0, 0.0),
    "fix_poles": boolean(True),
    "preserve_volume": boolean(True),
    "smooth_normals": boolean(False),
    "target_faces": integer(16, 50000, 2000),
    "use_mesh_symmetry": boolean(True),
    "preserve_sharp": boolean(False),
    "preserve_boundary": boolean(False),
    "sharp_angle_deg": number(0.0, 180.0, 32.0),
    "use_marked_edges": boolean(True),
    "curvature_weight": number(0.0, 1.0, 0.35),
    "pure_quads": boolean(True),
    "preserve_attributes": boolean(True),
    "seed": integer(0, 10000, 0),
}, required=("mode",))

SHAPE_KEY_EDIT_SCHEMA = obj({
    "operation": enum(SHAPE_KEY_OPS),
    "name": text(64),
    "new_name": nullable(text(64)),
    "value": nullable(number(-10.0, 10.0)),
    "slider_min": nullable(number(-10.0, 10.0)),
    "slider_max": nullable(number(-10.0, 10.0)),
    "from_mix": boolean(False),
    "deltas": nullable(array(_DELTA_ROW, 1, MAX_SHAPE_DELTAS)),
    "selector": VERTEX_SELECTOR,
    "offset": nullable(vector()),
    "scale": nullable(vector(limit=1000)),
    "mode": enum(SHAPE_DELTA_MODES, "ADD"),
    "use_topology": boolean(False),
    "source_shape": nullable(text(64)),
    "blend": number(-2.0, 2.0, 1.0),
    "add": boolean(True),
}, required=("operation", "name"))

FCURVE_EDIT_SCHEMA = obj({
    "operation": enum(FCURVE_OPS),
    "data_path": text(128),
    "bone": nullable(text(64)),
    "index": integer(-1, 3, -1),
    "frame_start": nullable(number(-10000.0, 100000.0)),
    "frame_end": nullable(number(-10000.0, 100000.0)),
    "interpolation": nullable(enum(INTERP_TYPES)),
    "easing": nullable(enum(EASING_TYPES)),
    "handle_type": nullable(enum(HANDLE_TYPES)),
    "handle_left_offset": nullable(_HANDLE_OFFSET),
    "handle_right_offset": nullable(_HANDLE_OFFSET),
    "extrapolation": nullable(enum(EXTRAPOLATION_TYPES)),
    "fmodifier_type": nullable(enum(FMODIFIER_TYPES)),
    "fmodifier_settings": _FMOD_SETTINGS,
    "fmodifier_index": nullable(integer(0, 31)),
    "threshold": number(1e-7, 100.0, 1e-4),
}, required=("operation", "data_path"))

V330_MESH_PIPELINE_SCHEMAS = {
    "mesh_loop_cut": MESH_LOOP_CUT_SCHEMA,
    "mesh_remesh": MESH_REMESH_SCHEMA,
    "shape_key_edit": SHAPE_KEY_EDIT_SCHEMA,
    "fcurve_edit": FCURVE_EDIT_SCHEMA,
}
V330_MESH_PIPELINE_CREATE_KINDS = frozenset()
V330_MESH_PIPELINE_SCENE_KINDS = frozenset()
V330_MESH_PIPELINE_TOPOLOGY_KINDS = frozenset({"mesh_loop_cut", "mesh_remesh"})
V330_MESH_PIPELINE_MUTATIONS = {
    "mesh_loop_cut": ("object", "mesh"),
    "mesh_remesh": ("object", "mesh"),
    "shape_key_edit": ("object", "mesh"),
    "fcurve_edit": ("object", "animation"),
}
V330_MESH_PIPELINE_GEOMETRY_KEEPS = frozenset(V330_MESH_PIPELINE_SCHEMAS)
V330_MESH_PIPELINE_NOTES = {
    "mesh_loop_cut": "Pure-BMesh loop cut: resolves seed edge_indices or Selector v2, expands quad edge ring, cuts 1..32, slides single-cut offset, captures out handles.",
    "mesh_remesh": "Bounded VOXEL (OpenVDB surface-cell pre-check) or QUADRIFLOW remeshing in isolated stage override.",
    "shape_key_edit": "Staged shape-key authoring: ADD, REMOVE (protects Basis), RENAME, SET_VALUE, SET_RANGE, SET_DELTAS (explicit or Vertex Selector v2), MIRROR, MIX_FROM_SHAPE.",
    "fcurve_edit": "Blender 5.3 slotted Action channelbag F-curve polish: SET_INTERPOLATION, SET_HANDLES, SET_EXTRAPOLATION, ADD_FMODIFIER, REMOVE_FMODIFIER, CLEAN.",
}


def _canon_mesh_loop_cut(result, _raw):
    p = result["parameters"]
    has_idx = bool(p.get("edge_indices"))
    has_sel = p.get("selector") is not None
    if has_idx == has_sel:
        raise ValueError("mesh_loop_cut requires exactly one of edge_indices or selector")
    if p["index_scope"] == "INITIAL" and p["topology_step"] != 0:
        raise ValueError("mesh_loop_cut INITIAL indexes require topology_step 0")
    if has_sel:
        validate_selector_v2(p["selector"])
    if p.get("expect_count") is not None:
        normalize_expect_count(p["expect_count"])
        if has_sel and p["selector"].get("expect") is not None:
            raise ValueError("Specify expect inside selector or top-level expect_count, not both")
    if p.get("out") is not None:
        validate_out_spec(p["out"])


def _canon_mesh_remesh(result, _raw):
    p = result["parameters"]
    if p["mode"] == "VOXEL" and p["voxel_size"] <= 0.0:
        raise ValueError("mesh_remesh VOXEL requires positive voxel_size")
    if p["mode"] in {"QUADRIFLOW", "RETOPOLOGY"} and not 16 <= p["target_faces"] <= 50000:
        raise ValueError(f"mesh_remesh {p['mode']} target_faces must be 16..50000")


def _canon_shape_key_edit(result, raw):
    p = result["parameters"]
    op = p["operation"]
    lo, hi = p.get("slider_min"), p.get("slider_max")
    if lo is not None and hi is not None and lo >= hi:
        raise ValueError("shape_key_edit slider_min must be strictly less than slider_max")
    if op == "RENAME":
        if not p.get("new_name") or p["new_name"] == p["name"]:
            raise ValueError("shape_key_edit RENAME requires a distinct new_name")
    elif op == "SET_VALUE":
        if p.get("value") is None:
            raise ValueError("shape_key_edit SET_VALUE requires value")
    elif op == "SET_RANGE":
        if lo is None and hi is None:
            raise ValueError("shape_key_edit SET_RANGE requires slider_min and/or slider_max")
    elif op == "SET_DELTAS":
        raw_deltas = (raw.get("parameters") or {}).get("deltas") if isinstance(raw, dict) else None
        has_deltas = p.get("deltas") is not None
        has_sel = p.get("selector") is not None
        if has_deltas == has_sel:
            raise ValueError("shape_key_edit SET_DELTAS requires either deltas or selector, not both")
        if has_deltas:
            src_rows = raw_deltas if isinstance(raw_deltas, list) else p["deltas"]
            norm = []
            for row in src_rows:
                idx = row[0]
                if type(idx) is not int or not 0 <= idx < MAX_VERTICES:
                    raise ValueError(f"shape_key_edit delta vertex index must be int in 0..{MAX_VERTICES - 1}")
                dx, dy, dz = float(row[1]), float(row[2]), float(row[3])
                if not all(math.isfinite(c) and abs(c) <= 100000.0 for c in (dx, dy, dz)):
                    raise ValueError("shape_key_edit delta offsets must be finite and within +-100000")
                norm.append([idx, dx, dy, dz])
            p["deltas"] = norm
        else:
            validate_vertex_selector(p["selector"])
            if p.get("offset") is None and p.get("scale") is None:
                raise ValueError("shape_key_edit SET_DELTAS with selector requires offset and/or scale")
            if p.get("scale") is not None and any(abs(c) < 1e-6 for c in p["scale"]):
                raise ValueError("shape_key_edit scale components must be nonzero")
    elif op == "MIX_FROM_SHAPE":
        if not p.get("source_shape"):
            raise ValueError("shape_key_edit MIX_FROM_SHAPE requires source_shape")


def _canon_fcurve_edit(result, raw):
    p = result["parameters"]
    op, dpath = p["operation"], p["data_path"]
    if dpath.startswith("_") or ".." in dpath or any(tok in dpath.lower() for tok in _FORBIDDEN_PATH_TOKENS):
        raise ValueError(f"fcurve_edit disallowed data_path: {dpath!r}")
    f0, f1 = p.get("frame_start"), p.get("frame_end")
    if f0 is not None and f1 is not None and f0 > f1:
        raise ValueError("fcurve_edit frame_start cannot exceed frame_end")
    if op == "SET_INTERPOLATION":
        if p.get("interpolation") is None and p.get("easing") is None:
            raise ValueError("fcurve_edit SET_INTERPOLATION requires interpolation and/or easing")
    elif op == "SET_HANDLES":
        if p.get("handle_type") is None and p.get("handle_left_offset") is None and p.get("handle_right_offset") is None:
            raise ValueError("fcurve_edit SET_HANDLES requires handle_type or handle_left_offset/handle_right_offset")
    elif op == "SET_EXTRAPOLATION":
        if p.get("extrapolation") is None:
            raise ValueError("fcurve_edit SET_EXTRAPOLATION requires extrapolation")
    elif op == "ADD_FMODIFIER":
        if p.get("fmodifier_type") is None:
            raise ValueError("fcurve_edit ADD_FMODIFIER requires fmodifier_type")
        raw_s = (raw.get("parameters") or {}).get("fmodifier_settings") or {} if isinstance(raw, dict) else p.get("fmodifier_settings") or {}
        screen_settings(raw_s)
        p["fmodifier_settings"] = copy.deepcopy(raw_s)
    elif op == "REMOVE_FMODIFIER":
        if p.get("fmodifier_index") is None and p.get("fmodifier_type") is None:
            raise ValueError("fcurve_edit REMOVE_FMODIFIER requires fmodifier_index or fmodifier_type")


def v330_mesh_pipeline_spec_rules():
    return {
        "mesh_loop_cut": _canon_mesh_loop_cut,
        "mesh_remesh": _canon_mesh_remesh,
        "shape_key_edit": _canon_shape_key_edit,
        "fcurve_edit": _canon_fcurve_edit,
    }


def v330_mesh_pipeline_references(_operation):
    return []


def v330_mesh_pipeline_work_counts(kind, params, base_counts):
    if kind not in V330_MESH_PIPELINE_SCHEMAS:
        return None
    v, e, f = int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
    if kind == "mesh_loop_cut":
        cuts = int(params.get("cuts", 1))
        ring_est = max(len(params.get("edge_indices") or ()), min(e, 64))
        return min(MAX_VERTICES, v + ring_est * cuts), min(MAX_FACES, e + ring_est * (3 * cuts + 1)), min(MAX_FACES, f + ring_est * (cuts + 1))
    if kind == "mesh_remesh":
        if params.get("mode") in {"QUADRIFLOW", "RETOPOLOGY"}:
            tf = int(params.get("target_faces", 2000))
            return min(MAX_VERTICES, tf + 2), min(MAX_FACES, tf * 2), min(MAX_FACES, tf)
        return v, e, f
    return v, e, f


# --- Pure-Python validation & dependency extraction for widened typed modifiers ---

_ARRAY_PTR_FIELDS = ("curve", "offset_object", "start_cap", "end_cap")


def validate_widened_modifier(kind, target, params):
    """Cross-field validation for widened ARRAY, BOOLEAN, BEVEL, and DISPLACE typed modifiers."""
    mtype, settings = params["type"], params["settings"]
    if mtype == "ARRAY":
        for field in _ARRAY_PTR_FIELDS:
            if settings.get(field) == target:
                raise ValueError(f"ARRAY {field} cannot be the modified object itself")
        if settings.get("fit_type") == "FIT_CURVE" and not settings.get("curve"):
            raise ValueError("ARRAY fit_type FIT_CURVE requires a curve object")
    elif mtype == "BOOLEAN":
        op_type = settings.get("operand_type")
        has_obj = settings.get("operand") is not None
        has_col = settings.get("collection") is not None
        if has_obj and has_col:
            raise ValueError("BOOLEAN cannot set both operand and collection")
        if op_type == "COLLECTION" and has_obj:
            raise ValueError("BOOLEAN operand_type COLLECTION cannot set an object operand")
        if op_type == "OBJECT" and has_col:
            raise ValueError("BOOLEAN operand_type OBJECT cannot set a collection")
        if kind == "modifier_add":
            if op_type == "COLLECTION" or has_col:
                if not has_col:
                    raise ValueError("BOOLEAN COLLECTION modifier requires a collection name")
                settings["operand_type"] = "COLLECTION"
            elif not has_obj:
                raise ValueError("BOOLEAN OBJECT modifier requires a staged operand")
        elif has_col and op_type is None:
            settings["operand_type"] = "COLLECTION"
    elif mtype == "DISPLACE":
        if settings.get("texture_object") == target:
            raise ValueError("DISPLACE texture_object cannot be the modified object itself")
    elif mtype == "BEVEL":
        if settings.get("limit_method") == "VGROUP" and "vertex_group" in settings and not settings["vertex_group"]:
            raise ValueError("BEVEL limit_method VGROUP requires a non-empty vertex_group name")


def widened_modifier_references(params):
    """Extract read-only staged object references from widened ARRAY / DISPLACE settings."""
    mtype, settings = params["type"], params["settings"]
    if mtype == "ARRAY":
        return [settings[f] for f in _ARRAY_PTR_FIELDS if settings.get(f) is not None]
    if mtype == "DISPLACE" and settings.get("texture_object") is not None:
        return [settings["texture_object"]]
    return []


def widened_modifier_multiplier(mtype, settings):
    """Pure-Python work multiplier for widened ARRAY / BEVEL in ``estimated_work``."""
    if mtype == "ARRAY":
        if settings.get("fit_type") in ("FIT_LENGTH", "FIT_CURVE"):
            return 64
        return int(settings.get("count", 2))
    if mtype == "BEVEL":
        seg = int(settings.get("segments", 1))
        mitered = (settings.get("miter_outer", "MITER_SHARP"), settings.get("miter_inner", "MITER_SHARP")) != ("MITER_SHARP", "MITER_SHARP")
        return (3 if mitered else 1) * (seg + 1) ** 2 + 4
    return None
