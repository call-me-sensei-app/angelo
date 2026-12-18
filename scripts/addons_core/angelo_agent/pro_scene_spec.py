# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for Transformable Group Objects, Collection Modifiers, Live Primitives, Instanced Modifiers, Multi-Object Edit & Pro Spline Toolkit (NO_NUMPY_OK)."""

from .action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

GROUP_OPS = (
    "GROUP_SELECTION", "UNGROUP", "ADD_COLLECTION_MODIFIER",
    "SYNC_COLLECTION_MODIFIER", "OPEN_GROUP", "CLOSE_GROUP", "TOGGLE_GROUP_BBOX",
)
GROUP_MOD_TYPES = ("BEVEL", "SUBSURF", "SOLIDIFY", "MIRROR", "WEIGHTED_NORMAL")
PRIMITIVE_TYPES = ("CUBE", "SPHERE", "CYLINDER", "CONE", "TORUS", "CAPSULE", "GEAR", "STAIRS")
INST_MOD_OPS = ("LINK_MODIFIER", "SYNC_MODIFIERS", "UNLINK_MODIFIER")
MULTI_EDIT_PROPS = (
    "LOCATION", "ROTATION_EULER", "SCALE", "HIDE_VIEWPORT", "HIDE_RENDER",
    "DISPLAY_TYPE", "SHOW_WIRE", "PASS_INDEX", "COLOR",
)
MULTI_EDIT_MODES = ("SET", "ADD_DELTA", "MULTIPLY")
SPLINE_PRO_OPS = (
    "OFFSET_OUTLINE", "CHAMFER_FILLET", "BRIDGE_SPLINES",
    "TRIM_ENDPOINTS", "RESAMPLE_ARC_LENGTH", "BOOLEAN_2D",
    "BOOLEAN_3D", "SWEEP", "LOFT",
)

GROUP_OBJECT_SCHEMA = obj({
    "operation": enum(GROUP_OPS, "GROUP_SELECTION"),
    "group_name": text(64, "Angelo_Group"),
    "member_objects": array(text(64), 0, 64, []),
    "pivot": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.0]),
    "center_pivot": boolean(True),
    "modifier_type": enum(GROUP_MOD_TYPES, "BEVEL"),
    "modifier_params": obj({
        "width": number(0.0, 10.0, 0.02),
        "segments": integer(1, 8, 2),
        "levels": integer(1, 4, 2),
        "thickness": number(-5.0, 5.0, 0.05),
        "use_axis_x": boolean(True),
    }),
}, required=("operation",))

LIVE_PRIMITIVE_SCHEMA = obj({
    "primitive_type": enum(PRIMITIVE_TYPES, "CUBE"),
    "size": number(0.0005, 500.0, 1.5),
    "radius": number(0.00025, 250.0, 0.6),
    "minor_radius": number(0.0001, 100.0, 0.2),
    "depth": number(0.0002, 500.0, 1.4),
    "segments": integer(4, 128, 24),
    "rings": integer(3, 64, 12),
    "teeth": integer(4, 64, 12),
    "steps": integer(2, 64, 8),
    "smooth_shade": boolean(True),
}, required=("primitive_type",))

INSTANCED_MODIFIER_SCHEMA = obj({
    "operation": enum(INST_MOD_OPS, "LINK_MODIFIER"),
    "source_object": text(64),
    "target_objects": array(text(64), 1, 64),
    "modifier_name": nullable(text(64)),
}, required=("operation", "source_object", "target_objects"))

MULTI_PROPERTY_SCHEMA = obj({
    "target_objects": array(text(64), 1, 128),
    "property_name": enum(MULTI_EDIT_PROPS, "LOCATION"),
    "mode": enum(MULTI_EDIT_MODES, "SET"),
    "vector_value": nullable(array(number(-1e5, 1e5), 3, 4)),
    "scalar_value": nullable(number(-1e5, 1e5)),
    "bool_value": nullable(boolean(False)),
    "enum_value": nullable(enum(("TEXTURED", "SOLID", "WIRE", "BOUNDS"), "SOLID")),
}, required=("target_objects", "property_name"))

SPLINE_PRO_SCHEMA = obj({
    "operation": enum(SPLINE_PRO_OPS, "OFFSET_OUTLINE"),
    "offset_distance": number(-50.0, 50.0, 0.15),
    "fillet_radius": number(0.00005, 50.0, 0.12),
    "fillet_segments": integer(1, 16, 4),
    "trim_start": number(0.0, 0.9, 0.1),
    "trim_end": number(0.0, 0.9, 0.1),
    "resample_count": integer(4, 512, 32),
    "boolean_op": enum(("UNION", "DIFFERENCE", "INTERSECT"), "UNION"),
    "second_spline_object": nullable(text(64)),
    "sweep_profile_object": nullable(text(64)),
    "rail_spline_objects": array(text(64), 0, 8, []),
    "loft_segments": integer(4, 128, 24),
    "sweep_twist_deg": number(-1440.0, 1440.0, 0.0),
    "sweep_taper": number(0.05, 5.0, 1.0),
    "cap_ends": boolean(True),
    "output_mesh_name": nullable(text(64)),
}, required=("operation",))

PRO_SCENE_SCHEMAS = {
    "scene_group_object": GROUP_OBJECT_SCHEMA,
    "live_primitive_update": LIVE_PRIMITIVE_SCHEMA,
    "instanced_modifier_sync": INSTANCED_MODIFIER_SCHEMA,
    "multi_object_property_edit": MULTI_PROPERTY_SCHEMA,
    "spline_pro_ops": SPLINE_PRO_SCHEMA,
}
PRO_SCENE_SCENE_KINDS = frozenset({
    "scene_group_object", "instanced_modifier_sync", "multi_object_property_edit",
})
PRO_SCENE_MUTATIONS = {
    "scene_group_object": ("object", "modifiers"),
    "live_primitive_update": ("object", "mesh"),
    "instanced_modifier_sync": ("object", "modifiers"),
    "multi_object_property_edit": ("object",),
    "spline_pro_ops": ("object", "curve"),
}
PRO_SCENE_GEOMETRY_KEEPS = frozenset(PRO_SCENE_SCHEMAS.keys())
PRO_SCENE_NOTES = {
    "scene_group_object": (
        "scene_group_object: creates real transformable pivot-centered Group Objects with collection "
        "hierarchies and synced Collection Modifiers (Bevel, Subsurf, Solidify, Mirror, Weighted Normal)."
    ),
    "live_primitive_update": (
        "live_primitive_update: regenerates non-destructive Live Parametric Primitives (Cube, Sphere, "
        "Cylinder, Cone, Torus, Capsule, Gear, Stairs) preserving object transform, materials, and modifiers."
    ),
    "instanced_modifier_sync": (
        "instanced_modifier_sync: links and synchronizes modifiers and their settings cleanly across "
        "multiple objects with shared parameter provenance."
    ),
    "multi_object_property_edit": (
        "multi_object_property_edit: batch-edits transforms, visibility, pass indices, display mode, and "
        "colors across multi-object selections using a strict safe allowlist and full undo rollback."
    ),
    "spline_pro_ops": (
        "spline_pro_ops: executes parametric Pro Spline editing (Offset/Outline, Corner Fillet, "
        "Spline Bridge, Trim, Arc-Length Resample, 2D & 3D Boolean, Parallel-Transport Sweep, and Multi-Rail Loft)."
    ),
}


def pro_scene_spec_rules():
    def _canon_multi(result, _raw):
        p = result["parameters"]
        prop = p["property_name"]
        if prop in {"LOCATION", "ROTATION_EULER", "SCALE", "COLOR"} and p.get("vector_value") is None:
            raise ValueError(f"multi_object_property_edit {prop} requires vector_value")
        if prop in {"HIDE_VIEWPORT", "HIDE_RENDER", "SHOW_WIRE"} and p.get("bool_value") is None:
            raise ValueError(f"multi_object_property_edit {prop} requires bool_value")
        if prop == "PASS_INDEX" and p.get("scalar_value") is None:
            raise ValueError("multi_object_property_edit PASS_INDEX requires scalar_value")
    def _canon_spline(result, _raw):
        p = result["parameters"]
        if p["operation"] in {"BOOLEAN_2D", "BOOLEAN_3D"} and not p.get("second_spline_object"):
            raise ValueError(f"spline_pro_ops {p['operation']} requires second_spline_object")
        if p["operation"] == "SWEEP" and not p.get("sweep_profile_object"):
            raise ValueError("spline_pro_ops SWEEP requires sweep_profile_object")
        if float(p.get("trim_start", 0.0)) + float(p.get("trim_end", 0.0)) >= 0.98:
            raise ValueError("spline_pro_ops trim_start + trim_end must be < 0.98")
    return {"multi_object_property_edit": _canon_multi, "spline_pro_ops": _canon_spline}


def pro_scene_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    refs = []
    if kind == "scene_group_object":
        refs.extend(h for h in p.get("member_objects", ()) if isinstance(h, str) and h.strip())
    elif kind == "instanced_modifier_sync":
        if isinstance(p.get("source_object"), str) and p["source_object"].strip():
            refs.append(p["source_object"])
        refs.extend(h for h in p.get("target_objects", ()) if isinstance(h, str) and h.strip())
    elif kind == "multi_object_property_edit":
        refs.extend(h for h in p.get("target_objects", ()) if isinstance(h, str) and h.strip())
    elif kind == "spline_pro_ops":
        for k in ("second_spline_object", "sweep_profile_object"):
            if isinstance(p.get(k), str) and p[k].strip():
                refs.append(p[k])
        refs.extend(h for h in p.get("rail_spline_objects", ()) if isinstance(h, str) and h.strip())
    return refs
