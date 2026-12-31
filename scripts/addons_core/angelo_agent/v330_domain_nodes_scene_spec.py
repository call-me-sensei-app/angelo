# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 Nodes, Shading, Images, Attributes, Physics, GP & Scene Hygiene specs (NO_NUMPY_OK).

Defines 8 missing native domain action kinds:
- ``modifier_input_set``: GN modifier inputs by name/Socket_n, attach GN group, multi-target apply stack
- ``node_graph_patch``: provenance-free structural patching across Material/World/Light/Geometry/Compositor
- ``material_pbr_setup``: unified PBR builder (scalars or workspace images) with deterministic node names
- ``image_manage``: NEW/LOAD/PACK/UNPACK/RESIZE/FLIP/INVERT/ROTATE/SAVE_AS/UDIM_TILE (workspace sandboxed)
- ``attribute_fill``: CREATE/FILL/CONVERT/REMOVE mesh attributes (UNIFORM/GRADIENT/CAVITY/VERTEX_GROUP/SELECTOR_MAP/EXPR)
- ``rigidbody_setup``: RigidBody world + objects + shapes + physics + constraints
- ``gp_draw``: Data-API Grease Pencil v3 strokes and non-modal shapes (LINE/ARC/BOX/CIRCLE/POLYLINE/CURVE)
- ``scene_hygiene_ops``: ORPHANS_PURGE (dry_run default), DATA_TRANSFER, BULK_SET, OBJECTS_RENAME,
  COLLECTION_MANAGE, WORLD_SETUP, VIEW_LAYER_PASSES, BLEND_APPEND_LINK
"""

import math
import os
from pathlib import Path

from .action_schema_types import (
    HANDLE, array, boolean, enum, integer, nullable, number, obj, text, vector,
)
from .action_selectors_v2 import OBJECT_SET_SCHEMA, SELECTOR_V2_INNER, validate_object_set, validate_selector_v2
from .safe_math_ast import compile_expr

MOD_INPUT_OPS = ("SET_INPUTS", "INSPECT", "ATTACH_GROUP", "APPLY_STACK")
PATCH_DOMAINS = ("MATERIAL", "WORLD", "LIGHT", "GEOMETRY", "COMPOSITOR")
PATCH_STEP_OPS = ("add", "link", "unlink", "set", "remove", "zone_add", "group_create", "socket_item_add", "socket_item_remove", "layout")
ZONE_TYPES = ("REPEAT", "SIMULATION", "FOREACH")
IMAGE_OPS = ("NEW", "LOAD", "PACK", "UNPACK", "RESIZE", "FLIP", "INVERT", "ROTATE", "SAVE_AS", "UDIM_TILE")
IMAGE_FORMATS = ("PNG", "JPEG", "OPEN_EXR", "TIFF", "WEBP")
ATTR_OPS = ("CREATE", "FILL", "CONVERT", "REMOVE")
ATTR_DOMAINS = ("POINT", "EDGE", "FACE", "CORNER")
ATTR_TYPES = ("FLOAT", "INT", "FLOAT_VECTOR", "FLOAT_COLOR", "BYTE_COLOR", "BOOLEAN")
ATTR_FILL_MODES = ("UNIFORM", "GRADIENT", "CAVITY", "VERTEX_GROUP", "SELECTOR_MAP", "EXPR")
RB_OPS = ("WORLD_SETUP", "OBJECT_ADD", "OBJECT_REMOVE", "CONSTRAINT_ADD", "CONSTRAINT_REMOVE")
RB_SHAPES = ("BOX", "SPHERE", "CAPSULE", "CYLINDER", "CONE", "CONVEX_HULL", "MESH", "COMPOUND")
RB_CONSTRAINTS = ("FIXED", "POINT", "HINGE", "SLIDER", "PISTON", "GENERIC", "GENERIC_SPRING", "MOTOR")
GP_DRAW_OPS = ("STROKES_ADD", "SHAPE")
GP_SHAPES = ("LINE", "ARC", "BOX", "CIRCLE", "POLYLINE", "CURVE")
HYGIENE_OPS = (
    "ORPHANS_PURGE", "DATA_TRANSFER", "BULK_SET", "OBJECTS_RENAME",
    "COLLECTION_MANAGE", "WORLD_SETUP", "VIEW_LAYER_PASSES", "BLEND_APPEND_LINK",
)
COLLECTION_OPS = ("CREATE", "DELETE", "LINK", "UNLINK", "MOVE", "SET_FLAGS")
WORLD_MODES = ("COLOR", "SKY", "HDRI")
TRANSFER_TYPES = ("NORMALS", "UV", "VCOL", "VGROUP")
_ANY_SCALAR = {"oneOf": [{"type": "boolean"}, {"type": "number", "minimum": -1e9, "maximum": 1e9}, {"type": "string", "minLength": 0, "maxLength": 512}]}
_ANY_VALUE = nullable({"oneOf": [_ANY_SCALAR, {"type": "array", "items": _ANY_SCALAR, "minItems": 0, "maxItems": 32}]})
_PTR_MAP = {"type": "object", "properties": {}, "additionalProperties": _ANY_SCALAR, "maxProperties": 8}
_OPEN_VAL = {"oneOf": [_ANY_SCALAR, {"type": "array", "items": _ANY_SCALAR, "minItems": 0, "maxItems": 32}, _PTR_MAP, {"type": "null"}]}
_OPEN_DICT = {"type": "object", "properties": {}, "additionalProperties": _OPEN_VAL, "maxProperties": 64, "default": {}}
_RGBA = lambda default: array(number(0.0, 1.0), 4, 4, default)  # noqa: E731
_SCALAR_OR_PATH = {"oneOf": [number(0.0, 100.0), text(512)]}
_RGBA_OR_PATH = {"oneOf": [array(number(0.0, 1.0), 3, 4), text(512)]}

MODIFIER_INPUT_SET_SCHEMA = obj({
    "operation": enum(MOD_INPUT_OPS, "SET_INPUTS"),
    "modifier": nullable(text(64)),
    "node_group": nullable(text(64)),
    "inputs": _OPEN_DICT,
    "attribute_toggles": _OPEN_DICT,
    "which": {"oneOf": [text(96), array(text(64), 1, 64), {"type": "null"}], "default": None},
    "as_shapekey": boolean(False),
}, required=("operation",))

_PATCH_STEP = obj({
    "op": enum(PATCH_STEP_OPS),
    "id": nullable(text(64)),
    "node": nullable(text(64)),
    "type": nullable(text(96)),
    "from_node": nullable(text(64)),
    "from_socket": nullable(text(64)),
    "to_node": nullable(text(64)),
    "to_socket": nullable(text(64)),
    "property": nullable(text(64)),
    "socket": nullable(text(64)),
    "value": _ANY_VALUE,
    "zone_type": nullable(enum(ZONE_TYPES)),
    "group_name": nullable(text(64)),
    "node_names": array(text(64), 0, 64, []),
    "item_collection": nullable(text(64)),
    "item_name": nullable(text(64)),
    "socket_type": nullable(text(32)),
    "item_index": nullable(integer(0, 256)),
    "location": nullable(array(number(-1e4, 1e4), 2, 2)),
    "frames": boolean(False),
    "reroutes": boolean(False),
}, required=("op",))

NODE_GRAPH_PATCH_SCHEMA = obj({
    "domain": enum(PATCH_DOMAINS, "MATERIAL"),
    "material": nullable(text(64)),
    "modifier": nullable(text(64)),
    "node_group": nullable(text(64)),
    "auto_layout": boolean(True),
    "steps": array(_PATCH_STEP, 1, 64),
}, required=("domain", "steps"))

MATERIAL_PBR_SETUP_SCHEMA = obj({
    "material_name": text(64, default="AngeloPBR"),
    "on_exists": enum(("ERROR", "REUSE", "RENAME"), "ERROR"),
    "slot_index": nullable(integer(-1, 31)),
    "base_color": nullable(_RGBA_OR_PATH),
    "metallic": nullable(_SCALAR_OR_PATH),
    "roughness": nullable(_SCALAR_OR_PATH),
    "normal": nullable(text(512)),
    "normal_strength": number(0.0, 10.0, 1.0),
    "emission": nullable(_RGBA_OR_PATH),
    "emission_strength": number(0.0, 1000.0, 0.0),
    "alpha": nullable(_SCALAR_OR_PATH),
    "displacement": nullable(text(512)),
    "displacement_scale": number(0.0, 10.0, 0.1),
    "ior": number(1.0, 4.0, 1.45),
    "coat_weight": number(0.0, 1.0, 0.0),
    "mapping": nullable(obj({"location": vector([0, 0, 0]), "rotation": vector([0, 0, 0], limit=2 * math.pi),
                             "scale": vector([1, 1, 1], limit=1000)})),
})

IMAGE_MANAGE_SCHEMA = obj({
    "operation": enum(IMAGE_OPS, "NEW"),
    "image_name": nullable(text(64)),
    "name": nullable(text(64)),
    "filepath": nullable(text(512)),
    "width": integer(1, 8192, 1024),
    "height": integer(1, 8192, 1024),
    "color": _RGBA([0.5, 0.5, 0.5, 1.0]),
    "float_buffer": boolean(False),
    "alpha": boolean(True),
    "flip_x": boolean(True),
    "flip_y": boolean(False),
    "invert_channels": array(boolean(True), 4, 4, [True, True, True, False]),
    "degrees": integer(90, 270, 90),
    "file_format": enum(IMAGE_FORMATS, "PNG"),
    "overwrite": boolean(False),
    "tile_op": enum(("ADD", "FILL", "REMOVE"), "ADD"),
    "tile_number": integer(1001, 2000, 1002),
}, required=("operation",))

ATTRIBUTE_FILL_SCHEMA = obj({
    "operation": enum(ATTR_OPS, "FILL"),
    "name": text(64),
    "domain": enum(ATTR_DOMAINS, "POINT"),
    "data_type": enum(ATTR_TYPES, "FLOAT_COLOR"),
    "fill_mode": enum(ATTR_FILL_MODES, "UNIFORM"),
    "value": _ANY_VALUE,
    "color_a": _RGBA([0.0, 0.0, 0.0, 1.0]),
    "color_b": _RGBA([1.0, 1.0, 1.0, 1.0]),
    "axis": enum(("X", "Y", "Z"), "Z"),
    "vertex_group": nullable(text(64)),
    "selector": nullable(SELECTOR_V2_INNER),
    "expr": nullable(text(512)),
    "target_domain": nullable(enum(ATTR_DOMAINS)),
    "target_type": nullable(enum(ATTR_TYPES)),
}, required=("operation", "name"))

RIGIDBODY_SETUP_SCHEMA = obj({
    "operation": enum(RB_OPS, "OBJECT_ADD"),
    "body_type": enum(("ACTIVE", "PASSIVE"), "ACTIVE"),
    "shape": enum(RB_SHAPES, "CONVEX_HULL"),
    "mass": number(0.001, 1e6, 1.0),
    "friction": number(0.0, 1.0, 0.5),
    "bounciness": number(0.0, 1.0, 0.0),
    "collision_margin": number(0.0, 1.0, 0.04),
    "kinematic": boolean(False),
    "substeps_per_frame": integer(1, 100, 10),
    "solver_iterations": integer(1, 100, 10),
    "time_scale": number(0.01, 10.0, 1.0),
    "constraint_type": enum(RB_CONSTRAINTS, "FIXED"),
    "object1": nullable(HANDLE),
    "object2": nullable(HANDLE),
    "disable_collisions": boolean(True),
    "use_breaking": boolean(False),
    "breaking_threshold": number(0.001, 1e6, 10.0),
}, required=("operation",))

_GP_STROKE = obj({
    "points": array(vector(), 2, 2048),
    "radius": number(0.0001, 10.0, 0.01),
    "opacity": number(0.0, 1.0, 1.0),
    "cyclic": boolean(False),
}, required=("points",))

GP_DRAW_SCHEMA = obj({
    "operation": enum(GP_DRAW_OPS, "STROKES_ADD"),
    "layer": text(64, default="Lines"),
    "frame": integer(-10000, 100000, 1),
    "material_index": integer(0, 64, 0),
    "strokes": array(_GP_STROKE, 0, 256, []),
    "shape": enum(GP_SHAPES, "LINE"),
    "points": array(vector(), 0, 256, []),
    "center": vector([0.0, 0.0, 0.0]),
    "size": array(number(0.0001, 1000.0), 2, 2, [1.0, 1.0]),
    "radius": number(0.0001, 1000.0, 1.0),
    "segments": integer(3, 256, 32),
    "start_angle_deg": number(-360.0, 360.0, 0.0),
    "end_angle_deg": number(-360.0, 360.0, 180.0),
    "stroke_radius": number(0.0001, 10.0, 0.01),
    "opacity": number(0.0, 1.0, 1.0),
    "cyclic": boolean(False),
}, required=("operation",))

SCENE_HYGIENE_OPS_SCHEMA = obj({
    "operation": enum(HYGIENE_OPS, "ORPHANS_PURGE"),
    "dry_run": boolean(True),
    "datablock_types": array(text(32), 0, 32, []),
    "source_object": nullable(HANDLE),
    "target_object": nullable(HANDLE),
    "transfer_type": enum(TRANSFER_TYPES, "NORMALS"),
    "object_set": nullable(OBJECT_SET_SCHEMA),
    "property_path": nullable(text(128)),
    "value": _ANY_VALUE,
    "expr": nullable(text(512)),
    "pattern": nullable(text(128)),
    "find": nullable(text(64)),
    "replace": nullable(text(64)),
    "collection_op": enum(COLLECTION_OPS, "CREATE"),
    "collection": nullable(text(64)),
    "parent_collection": nullable(text(64)),
    "flags": _OPEN_DICT,
    "world_mode": enum(WORLD_MODES, "COLOR"),
    "world_color": _RGBA([0.05, 0.05, 0.05, 1.0]),
    "world_strength": number(0.0, 1000.0, 1.0),
    "sun_elevation_deg": number(-90.0, 90.0, 30.0),
    "sun_rotation_deg": number(-360.0, 360.0, 0.0),
    "hdri_path": nullable(text(512)),
    "view_layer": nullable(text(64)),
    "passes": _OPEN_DICT,
    "aovs": array(_OPEN_DICT, 0, 32, []),
    "lightgroups": array(_OPEN_DICT, 0, 32, []),
    "light_linking": nullable(_OPEN_DICT),
    "filepath": nullable(text(512)),
    "datablock_type": nullable(enum(("OBJECTS", "MATERIALS", "NODE_GROUPS", "COLLECTIONS", "MESHES", "WORLDS", "ACTIONS"))),
    "names": array(text(64), 0, 64, []),
    "link": boolean(False),
}, required=("operation",))

V330_NODES_SCENE_SCHEMAS = {
    "modifier_input_set": MODIFIER_INPUT_SET_SCHEMA,
    "node_graph_patch": NODE_GRAPH_PATCH_SCHEMA,
    "material_pbr_setup": MATERIAL_PBR_SETUP_SCHEMA,
    "image_manage": IMAGE_MANAGE_SCHEMA,
    "attribute_fill": ATTRIBUTE_FILL_SCHEMA,
    "rigidbody_setup": RIGIDBODY_SETUP_SCHEMA,
    "gp_draw": GP_DRAW_SCHEMA,
    "scene_hygiene_ops": SCENE_HYGIENE_OPS_SCHEMA,
}
V330_NODES_SCENE_SCENE_KINDS = frozenset({"image_manage", "scene_hygiene_ops"})
V330_NODES_SCENE_CREATE_KINDS = frozenset()
V330_NODES_SCENE_MUTATIONS = {
    "modifier_input_set": ("object", "modifiers", "node_groups", "mesh"),
    "node_graph_patch": ("object", "materials", "node_groups", "modifiers", "node_trees", "scene", "world"),
    "material_pbr_setup": ("object", "data", "materials", "images"),
    "image_manage": ("images",),
    "attribute_fill": ("object", "mesh"),
    "rigidbody_setup": ("scene", "object"),
    "gp_draw": ("object", "grease_pencil"),
    "scene_hygiene_ops": ("scene", "object", "world", "materials"),
}
V330_NODES_SCENE_GEOMETRY_KEEPS = frozenset(V330_NODES_SCENE_SCHEMAS)
V330_NODES_SCENE_NOTES = {
    "modifier_input_set": "Inspect/set GN modifier inputs by display name or Socket_n, attach GN groups, or apply modifier stacks.",
    "node_graph_patch": "Provenance-free structural graph patching across Material, World, Light, Geometry Nodes, and Compositor (auto-distributes nodes left-to-right without overlap by default via auto_layout=true or explicit op='layout').",
    "material_pbr_setup": "Unified Principled PBR builder accepting scalars or workspace image paths with deterministic node names.",
    "image_manage": "Workspace-sandboxed image NEW/LOAD/PACK/UNPACK/RESIZE/FLIP/INVERT/ROTATE/SAVE_AS (overwrite=false default)/UDIM_TILE.",
    "attribute_fill": "Create/convert/remove/fill mesh attributes via UNIFORM, GRADIENT, CAVITY, VERTEX_GROUP, SELECTOR_MAP, or =expr.",
    "rigidbody_setup": "Configure RigidBody world, active/passive bodies, collision shapes, physics, and rigid-body constraints.",
    "gp_draw": "Non-modal Data-API Grease Pencil v3 strokes and shapes (LINE/ARC/BOX/CIRCLE/POLYLINE/CURVE).",
    "scene_hygiene_ops": "ORPHANS_PURGE (dry_run default, skips fake_user), DATA_TRANSFER, BULK_SET, OBJECTS_RENAME, COLLECTION_MANAGE, WORLD_SETUP, VIEW_LAYER_PASSES, BLEND_APPEND_LINK.",
}


_DENIED_NODE_TYPES = frozenset({"ShaderNodeScript", "ShaderNodeTexIES", "CompositorNodeOutputFile"})


def is_denied_node_type(node_type):
    """True when ``node_type`` is a file-I/O, script, or import/export node denied by policy."""
    if not isinstance(node_type, str) or not node_type.strip():
        return True
    if node_type in _DENIED_NODE_TYPES:
        return True
    low = node_type.lower()
    return low.endswith("outputfile") or "import" in low or "export" in low or "script" in low


def _screen_raw_path(filepath):
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("filepath must be a non-empty string")
    if any(ord(c) < 32 or ord(c) == 127 for c in filepath):
        raise ValueError("filepath contains control characters")
    if ".." in Path(filepath).parts:
        raise ValueError("Path traversal ('..') is forbidden outside workspace sandbox")
    return filepath


def validate_workspace_path(filepath, workspace_root=None):
    """Ensure ``filepath`` has no control chars or traversal outside required ``workspace_root``."""
    _screen_raw_path(filepath)
    if not isinstance(workspace_root, str) or not workspace_root.strip():
        raise ValueError("workspace_root is required for workspace path validation")
    root = Path(os.path.realpath(workspace_root))
    candidate = Path(filepath)
    resolved = Path(os.path.realpath(candidate if candidate.is_absolute() else root / candidate))
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path '{filepath}' escapes workspace sandbox '{root}'") from exc
    return str(resolved)


def _canon_image_manage(result, _raw):
    p = result["parameters"]
    op = p["operation"]
    if op in ("LOAD", "SAVE_AS"):
        if not p.get("filepath"):
            raise ValueError(f"image_manage {op} requires filepath")
        p["filepath"] = _screen_raw_path(p["filepath"])
    if op == "ROTATE" and p["degrees"] not in (90, 180, 270):
        raise ValueError("image_manage ROTATE degrees must be 90, 180, or 270")
    if op not in ("NEW", "LOAD") and not (p.get("image_name") or p.get("name")):
        raise ValueError(f"image_manage {op} requires image_name")


def _canon_attribute_fill(result, _raw):
    p = result["parameters"]
    if p["operation"] == "FILL":
        if p["fill_mode"] == "EXPR":
            if not p.get("expr"):
                raise ValueError("attribute_fill EXPR requires expr")
            compile_expr(p["expr"], allowed_vars=("x", "y", "z", "nx", "ny", "nz", "i", "n", "u", "v"), require_prefix=True)
        elif p["fill_mode"] == "SELECTOR_MAP":
            if p.get("selector") is None:
                raise ValueError("attribute_fill SELECTOR_MAP requires selector")
            validate_selector_v2(p["selector"])
        elif p["fill_mode"] == "VERTEX_GROUP" and not p.get("vertex_group"):
            raise ValueError("attribute_fill VERTEX_GROUP requires vertex_group")


def _canon_node_graph_patch(result, _raw):
    from . import rna_rules
    for step in result["parameters"]["steps"]:
        op = step["op"]
        if op == "add":
            if not step.get("type"):
                raise ValueError("node_graph_patch add step requires type")
            if is_denied_node_type(step["type"]):
                raise ValueError(f"node_graph_patch denies node type '{step['type']}'")
        if op == "set" and step.get("property"):
            rna_rules.screen_path(step["property"], struct="NODE")
        if op in ("link", "unlink") and not all(step.get(k) for k in ("from_node", "from_socket", "to_node", "to_socket")):
            raise ValueError(f"node_graph_patch {op} requires from_node, from_socket, to_node, to_socket")
        if op == "zone_add" and not step.get("zone_type"):
            raise ValueError("node_graph_patch zone_add requires zone_type")


def _canon_scene_hygiene(result, _raw):
    p = result["parameters"]
    op = p["operation"]
    if p.get("object_set") is not None:
        validate_object_set(p["object_set"])
    if op == "BULK_SET":
        if not p.get("property_path"):
            raise ValueError("scene_hygiene_ops BULK_SET requires property_path")
        if p.get("expr"):
            compile_expr(p["expr"], allowed_vars=("i", "n", "x", "y", "z"), require_prefix=True)
    elif op == "DATA_TRANSFER" and (not p.get("source_object") or not p.get("target_object")):
        raise ValueError("scene_hygiene_ops DATA_TRANSFER requires source_object and target_object")
    elif op == "WORLD_SETUP" and p["world_mode"] == "HDRI":
        if not p.get("hdri_path"):
            raise ValueError("WORLD_SETUP HDRI requires hdri_path")
        p["hdri_path"] = _screen_raw_path(p["hdri_path"])
    elif op == "BLEND_APPEND_LINK":
        if not p.get("filepath") or not p.get("datablock_type"):
            raise ValueError("BLEND_APPEND_LINK requires filepath and datablock_type")
        p["filepath"] = _screen_raw_path(p["filepath"])


def _canon_gp_draw(result, _raw):
    p = result["parameters"]
    if p["operation"] == "STROKES_ADD" and not p.get("strokes"):
        raise ValueError("gp_draw STROKES_ADD requires non-empty strokes")


def v330_nodes_scene_spec_rules():
    return {
        "image_manage": _canon_image_manage,
        "attribute_fill": _canon_attribute_fill,
        "node_graph_patch": _canon_node_graph_patch,
        "scene_hygiene_ops": _canon_scene_hygiene,
        "gp_draw": _canon_gp_draw,
    }


def v330_nodes_scene_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters") or {}
    refs = []
    if kind == "rigidbody_setup":
        refs.extend(p[k] for k in ("object1", "object2") if p.get(k))
    elif kind == "scene_hygiene_ops":
        refs.extend(p[k] for k in ("source_object", "target_object") if p.get(k))
    elif kind == "modifier_input_set":
        for val in (p.get("inputs") or {}).values():
            if isinstance(val, dict) and isinstance(val.get("object"), str):
                refs.append(val["object"])
    return refs


def v330_nodes_scene_work_counts(kind, params, base_counts):
    if kind not in V330_NODES_SCENE_SCHEMAS:
        return None
    v, e, f = int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
    if kind == "gp_draw":
        pts = sum(len(s.get("points", ())) for s in params.get("strokes", ())) + int(params.get("segments", 32))
        return max(v, pts), max(e, pts), f
    return v, e, f
