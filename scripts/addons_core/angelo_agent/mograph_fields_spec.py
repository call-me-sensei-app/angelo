# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for Universal Fields Stack, Cloner & Effectors, Voronoi Fracture, Tracer, and 3D Motion Text (NO_NUMPY_OK)."""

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

FIELD_TYPES = ("LINEAR", "SPHERICAL", "BOX", "SPLINE", "SURFACE", "OBJECT", "NOISE", "AUDIO", "DECAY", "DELAY", "FREEZE")
FIELD_MIX_MODES = ("NORMAL", "ADD", "SUBTRACT", "MULTIPLY", "SCREEN", "OVERLAY", "MIN", "MAX")
CLONER_MODES = ("LINEAR", "GRID", "RADIAL", "HONEYCOMB", "SPLINE", "SPLINE_BEAD", "SURFACE", "PARTITION", "STACK", "PACKING")
EFFECTOR_TYPES = ("PLAIN", "RANDOM", "STEP", "DELAY_SPRING", "TARGET_LOOKAT", "SPLINE_FOLLOW", "PUSH_APART", "SHADER", "FORMULA")
FRACTURE_DIST = ("UNIFORM", "CLUSTER_CENTER", "RADIAL")
TRACER_MODES = ("MOTION_PATHS", "CONNECT_OBJECTS")

FIELD_ENTRY_SCHEMA = obj({
    "name": text(48, "Field_01"),
    "field_type": enum(FIELD_TYPES, "SPHERICAL"),
    "mix_mode": enum(FIELD_MIX_MODES, "ADD"),
    "strength": number(0.0, 2.0, 1.0),
    "invert": boolean(False),
    "center": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.0]),
    "axis": array(number(-1.0, 1.0), 3, 3, [0.0, 0.0, 1.0]),
    "inner_radius": number(0.0, 1e3, 0.25),
    "outer_radius": number(0.0005, 1e4, 2.5),
    "noise_scale": number(0.01, 100.0, 2.0),
    "target_object": nullable(text(64)),
    "audio_freq_hz": number(20.0, 20000.0, 120.0),
    "audio_amp": number(0.0, 2.0, 1.0),
    "decay_rate": number(0.01, 1.0, 0.15),
    "delay_spring": number(0.0, 1.0, 0.4),
    "freeze_frame": integer(-1000, 10000, 12),
}, required=("field_type",))

FIELD_STACK_SCHEMA = obj({
    "operation": enum(("SET_STACK", "ADD_FIELD", "REMOVE_FIELD", "BAKE_TO_VERTEX_GROUP"), "SET_STACK"),
    "fields": array(FIELD_ENTRY_SCHEMA, 0, 16, []),
    "field_name": nullable(text(48)),
    "attribute_name": text(48, "angelo_field_weight"),
    "vertex_group": text(48, "AngeloFieldMask"),
    "frame": integer(-1000, 100000, 1),
    "live_update": boolean(False),
    "show_gizmos": boolean(True),
}, required=("operation",))

EFFECTOR_ENTRY_SCHEMA = obj({
    "effector": enum(EFFECTOR_TYPES, "PLAIN"),
    "strength": number(0.0, 4.0, 1.0),
    "offset": array(number(-100.0, 100.0), 3, 3, [0.0, 0.0, 0.0]),
    "rotation_deg": array(number(-360.0, 360.0), 3, 3, [0.0, 0.0, 0.0]),
    "scale": array(number(-1000.0, 1000.0), 3, 3, [1.0, 1.0, 1.0]),
    "push_apart_radius": number(0.0, 50.0, 0.5),
    "formula_freq": number(0.05, 50.0, 1.5),
    "seed": integer(0, 100000, 42),
}, required=("effector",))

CLONER_EFFECTOR_SCHEMA = obj({
    "mode": enum(CLONER_MODES, "GRID"),
    "count_x": integer(1, 512, 3),
    "count_y": integer(1, 512, 3),
    "count_z": integer(1, 128, 1),
    "total_clones": integer(0, 100000, 0),
    "spacing": array(number(0.0002, 500.0), 3, 3, [1.5, 1.5, 1.5]),
    "radius": number(0.0005, 500.0, 2.5),
    "bead_length": number(0.01, 50.0, 0.35),
    "surface_density": number(0.05, 5000.0, 12.0),
    "push_apart_radius": number(0.0, 50.0, 0.5),
    "formula_freq": number(0.05, 50.0, 1.5),
    "stack_axis": enum(("X", "Y", "Z"), "Z"),
    "pack_bounds": array(number(0.0, 500.0), 2, 3, [4.0, 4.0, 0.0]),
    "pack_padding": number(0.0, 10.0, 0.08),
    "source_mesh": nullable(text(64)),
    "spline_object": nullable(text(64)),
    "effector": enum(EFFECTOR_TYPES, "PLAIN"),
    "effectors": array(EFFECTOR_ENTRY_SCHEMA, 0, 8, []),
    "effector_offset": array(number(-100.0, 100.0), 3, 3, [0.0, 0.0, 0.8]),
    "effector_rotation_deg": array(number(-360.0, 360.0), 3, 3, [0.0, 0.0, 35.0]),
    "effector_scale": array(number(0.01, 20.0), 3, 3, [1.4, 1.4, 1.4]),
    "field_center": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.0]),
    "field_radius": number(0.0005, 1e4, 3.0),
    "realize_instances": boolean(False),
    "seed": integer(0, 100000, 42),
}, required=("mode",))

VORONOI_FRACTURE_SCHEMA = obj({
    "cell_count": integer(2, 64, 12),
    "seed": integer(0, 100000, 7),
    "distribution": enum(FRACTURE_DIST, "UNIFORM"),
    "explode_gap": number(0.0, 2.0, 0.03),
    "interior_material": nullable(text(64)),
    "separate_shards": boolean(False),
    "add_rigid_body": boolean(False),
}, required=("cell_count",))

TRACER_SCHEMA = obj({
    "target_objects": array(text(64), 1, 32),
    "mode": enum(TRACER_MODES, "MOTION_PATHS"),
    "frame_start": integer(-1000, 100000, 1),
    "frame_end": integer(-1000, 100000, 24),
    "step": integer(1, 30, 1),
    "bevel_depth": number(0.0, 0.5, 0.03),
    "tracer_name": text(64, "Angelo_Tracer"),
}, required=("target_objects",))

MOTION_TEXT_SCHEMA = obj({
    "text": text(256, "ANGELO"),
    "font_size": number(0.0005, 50.0, 1.0),
    "extrude_depth": number(0.0, 10.0, 0.25),
    "character_spacing": number(0.5, 5.0, 1.05),
    "align_x": enum(("LEFT", "CENTER", "RIGHT", "JUSTIFY"), "CENTER"),
    "effector_offset_z": number(-50.0, 50.0, 0.35),
    "field_center": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.0]),
    "field_radius": number(0.0005, 100.0, 2.5),
    "material_name": nullable(text(64)),
}, required=("text",))

MOGRAPH_SCHEMAS = {
    "mograph_field_stack": FIELD_STACK_SCHEMA,
    "mograph_cloner_effector": CLONER_EFFECTOR_SCHEMA,
    "voronoi_fracture": VORONOI_FRACTURE_SCHEMA,
    "mograph_tracer": TRACER_SCHEMA,
    "motion_text_3d": MOTION_TEXT_SCHEMA,
}
MOGRAPH_SCENE_KINDS = frozenset({"mograph_tracer"})
MOGRAPH_MUTATIONS = {
    "mograph_field_stack": ("object", "mesh", "modifiers"),
    "mograph_cloner_effector": ("object", "modifiers"),
    "voronoi_fracture": ("object", "mesh"),
    "mograph_tracer": ("object", "curve"),
    "motion_text_3d": ("object", "modifiers"),
}
MOGRAPH_GEOMETRY_KEEPS = frozenset(MOGRAPH_SCHEMAS.keys())
MOGRAPH_NOTES = {
    "mograph_field_stack": (
        "mograph_field_stack: evaluates stackable 3D falloff fields (Linear, Spherical, Box, Spline, "
        "Surface, Noise, Audio, Decay, Delay, Freeze) with blend modes into mesh attributes and vertex groups."
    ),
    "mograph_cloner_effector": (
        "mograph_cloner_effector: installs a live procedural Geometry Nodes Cloner (Linear/Grid/Radial/"
        "Honeycomb/Spline/Stack/Packing) modulated by stackable effectors and spherical field falloff."
    ),
    "voronoi_fracture": (
        "voronoi_fracture: shatters any mesh via exact 3D Voronoi half-space BMesh bisection into "
        "watertight convex shards with sealed interior faces and optional rigid-body separation."
    ),
    "mograph_tracer": (
        "mograph_tracer: builds beveled editable Spline curves tracing object motion paths or linking "
        "animated objects across frame_start..frame_end."
    ),
    "motion_text_3d": (
        "motion_text_3d: creates live non-destructive 3D typography on Geometry Nodes with fill, extrusion, "
        "character spacing, and per-glyph spherical field lift."
    ),
}


def mograph_spec_rules():
    def _canon_tracer(result, _raw):
        p = result["parameters"]
        if int(p["frame_end"]) < int(p["frame_start"]):
            raise ValueError("mograph_tracer frame_end must be >= frame_start")
    def _canon_fields(result, _raw):
        p = result["parameters"]
        if p["operation"] == "REMOVE_FIELD" and not p.get("field_name"):
            raise ValueError("mograph_field_stack REMOVE_FIELD requires field_name")
    return {"mograph_tracer": _canon_tracer, "mograph_field_stack": _canon_fields}


def mograph_references(operation):
    kind = operation.get("kind")
    p = operation.get("parameters", {})
    refs = []
    if kind == "mograph_field_stack":
        for f in p.get("fields", ()):
            if isinstance(f.get("target_object"), str) and f["target_object"].strip():
                refs.append(f["target_object"])
    elif kind == "mograph_cloner_effector":
        for k in ("source_mesh", "spline_object"):
            if isinstance(p.get(k), str) and p[k].strip():
                refs.append(p[k])
    elif kind == "mograph_tracer":
        for h in p.get("target_objects", ()):
            if isinstance(h, str) and h.strip():
                refs.append(h)
    return refs
