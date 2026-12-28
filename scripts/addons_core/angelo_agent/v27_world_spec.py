# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for v2.7.0 Terrain Erosion, Crowds, Sculpt Layers, Procedural Textures, Math Expr, Attr Viz & CAD Import (NO_NUMPY_OK)."""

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

SCULPT_LAYERS_PROP = "angelo_sculpt_layers_v1"
CAD_DIM_PROP = "angelo_cad_dimensions_v1"

TERRAIN_EROSION_SCHEMA = obj({
    "grid_size": integer(16, 192, 48),
    "terrain_size_m": number(1.0, 2000.0, 40.0),
    "height_scale": number(0.2, 500.0, 8.0),
    "hydraulic_steps": integer(1, 200, 35),
    "thermal_steps": integer(0, 100, 15),
    "rain_rate": number(0.001, 0.5, 0.02),
    "evaporation": number(0.01, 0.9, 0.15),
    "talus_angle_deg": number(15.0, 65.0, 36.0),
    "seed": integer(0, 100000, 27),
    "bake_masks": boolean(True),
    "biome_scatter": boolean(False),
    "biome_density": number(0.01, 5.0, 0.2),
}, required=("grid_size",))

CROWD_NAVMESH_SCHEMA = obj({
    "terrain_object": text(64),
    "agent_count": integer(2, 120, 12),
    "frames": integer(2, 240, 24),
    "max_slope_deg": number(5.0, 60.0, 28.0),
    "agent_speed_mps": number(0.2, 10.0, 1.35),
    "agent_radius_m": number(0.15, 2.0, 0.35),
    "seed": integer(0, 100000, 31),
    "crowd_prefix": text(48, "CrowdAgent"),
}, required=("terrain_object",))

SCULPT_LAYER_SCHEMA = obj({
    "operation": enum(("INIT_BASE", "ADD_LAYER", "STAMP_BRUSH", "UPDATE_LAYER", "REMOVE_LAYER", "BAKE_TO_MESH"), "STAMP_BRUSH"),
    "layer_name": nullable(text(48)),
    "strength": number(-2.0, 2.0, 1.0),
    "muted": boolean(False),
    "solo": boolean(False),
    "invert": boolean(False),
    "mask_vertex_group": nullable(text(48)),
    "brush_type": enum(("INFLATE", "CREASE", "SMOOTH", "FLATTEN", "GRAB"), "INFLATE"),
    "center": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.0]),
    "radius": number(0.0002, 500.0, 0.6),
    "brush_strength": number(-5.0, 5.0, 0.2),
}, required=("operation",))

PROC_NODE_OPS = (
    "BRICK_MORTAR", "PERLIN_ROCK", "HEX_SCALES", "FABRIC_WEAVE", "WOOD_GRAIN", "COBBLESTONE",
    "NOISE", "VORONOI", "GRADIENT", "WARP", "SLOPE_BLUR", "LEVELS", "HISTOGRAM_SCAN", "INVERT", "BLEND",
)

PROC_NODE_SCHEMA = obj({
    "id": text(32, "n0"),
    "op": enum(PROC_NODE_OPS, "NOISE"),
    "input_a": nullable(text(32)),
    "input_b": nullable(text(32)),
    "scale": number(0.5, 64.0, 6.0),
    "detail": number(0.0, 1.0, 0.6),
    "strength": number(0.0, 2.0, 0.5),
    "in_low": number(0.0, 1.0, 0.0),
    "in_high": number(0.0, 1.0, 1.0),
    "gamma": number(0.1, 5.0, 1.0),
    "position": number(0.0, 1.0, 0.5),
    "contrast": number(0.0, 1.0, 0.75),
    "blend_mode": enum(("MIX", "MULTIPLY", "ADD", "SCREEN", "MAX", "MIN"), "MIX"),
    "samples": integer(2, 12, 5),
    "octaves": integer(1, 6, 4),
    "angle_deg": number(-360.0, 360.0, 0.0),
    "seed": integer(0, 100000, 17),
}, required=("op",))

PROC_TEXTURE_SCHEMA = obj({
    "pattern": enum(("BRICK_MORTAR", "PERLIN_ROCK", "HEX_SCALES", "FABRIC_WEAVE", "WOOD_GRAIN", "COBBLESTONE"), "BRICK_MORTAR"),
    "nodes": array(PROC_NODE_SCHEMA, 0, 24, []),
    "resolution": integer(64, 1024, 256),
    "scale": number(1.0, 64.0, 6.0),
    "detail": number(0.0, 1.0, 0.6),
    "seed": integer(0, 100000, 17),
    "material_name": nullable(text(64)),
    "bake_seamless_maps": boolean(True),
}, required=("pattern",))

MATH_EXPR_SCHEMA = obj({
    "expression": text(256, "sin(x * 3.0) * cos(y * 3.0) * 0.25"),
    "output_target": enum(("OFFSET_Z", "OFFSET_NORMAL", "ATTRIBUTE"), "OFFSET_Z"),
    "attribute_name": text(48, "angelo_math_expr"),
    "modifier_name": text(48, "Angelo_MathExpr"),
}, required=("expression",))

ATTR_VIZ_SCHEMA = obj({
    "attribute_name": text(48, "angelo_field_weight"),
    "mode": enum(("HEATMAP_COLOR", "VECTOR_ARROWS", "BOTH"), "HEATMAP_COLOR"),
    "palette": enum(("VIRIDIS", "TURBO", "INFERNO"), "VIRIDIS"),
    "arrow_scale": number(0.01, 5.0, 0.25),
    "remove_overlay": boolean(False),
}, required=("attribute_name",))

CAD_IMPORT_SCHEMA = obj({
    "filepath": nullable(text(512)),
    "cad_text": nullable(text(32000)),
    "format": enum(("AUTO", "STEP", "IGES", "DXF", "DWG", "3DM"), "AUTO"),
    "unit_scale_m": number(1e-5, 100.0, 0.001),
    "auto_detect_units": boolean(True),
    "tessellation_segments": integer(8, 128, 32),
    "object_name": text(64, "Imported_CAD"),
    "create_live_dimensions": boolean(True),
    "preserve_assembly": boolean(False),
}, required=("format",))

V27_WORLD_SCHEMAS = {
    "terrain_erosion_sim": TERRAIN_EROSION_SCHEMA,
    "crowd_navmesh_sim": CROWD_NAVMESH_SCHEMA,
    "sculpt_layer_ops": SCULPT_LAYER_SCHEMA,
    "proc_texture_graph": PROC_TEXTURE_SCHEMA,
    "geonodes_math_expr": MATH_EXPR_SCHEMA,
    "attribute_visualizer": ATTR_VIZ_SCHEMA,
    "cad_import_ops": CAD_IMPORT_SCHEMA,
}
V27_WORLD_SCENE_KINDS = frozenset({"crowd_navmesh_sim", "cad_import_ops"})
V27_WORLD_MUTATIONS = {
    "terrain_erosion_sim": ("object", "mesh", "images"),
    "crowd_navmesh_sim": ("object", "mesh"),
    "sculpt_layer_ops": ("object", "mesh"),
    "proc_texture_graph": ("object", "mesh", "materials", "images"),
    "geonodes_math_expr": ("object", "modifiers"),
    "attribute_visualizer": ("object", "mesh", "modifiers"),
    "cad_import_ops": ("object", "mesh", "curve"),
}
V27_WORLD_GEOMETRY_KEEPS = frozenset(V27_WORLD_SCHEMAS.keys())
V27_WORLD_NOTES = {
    "terrain_erosion_sim": "terrain_erosion_sim: hydraulic shallow-water flux + thermal talus heightfield erosion generating Flow, Cliff, and Sediment masks.",
    "crowd_navmesh_sim": "crowd_navmesh_sim: legacy v2.7 walkable slope NavMesh + A* + RVO placeholder cone sim. For production instanced crowds (10 formations, Sidewalks, built-in/custom rigged actors, Teams, LOD & glTF/VAT export), prefer crowd_studio_ops.",
    "sculpt_layer_ops": "sculpt_layer_ops: non-destructive strength/mask/mute/solo multi-layer sculpt displacement stack.",
    "proc_texture_graph": "proc_texture_graph: seamless 4D-torus tileable procedural texture & height/normal map generator.",
    "geonodes_math_expr": "geonodes_math_expr: compiles safe AST math expressions directly into native Geometry Nodes math graphs.",
    "attribute_visualizer": "attribute_visualizer: builds live viewport color heatmap attributes and 3D vector arrow overlays.",
    "cad_import_ops": "cad_import_ops: native STEP, IGES, DXF, DWG, and 3DM CAD importer with live dimension annotations.",
}


def v27_world_spec_rules():
    def _canon_cad(result, raw):
        p = result["parameters"]
        if not p.get("filepath") and not p.get("cad_text"):
            raise ValueError("cad_import_ops requires filepath or cad_text")
        raw_p = (raw or {}).get("parameters") or {}
        # If caller explicitly passed unit_scale_m without explicitly asking for auto_detect_units, honor explicit scale!
        if "unit_scale_m" in raw_p and "auto_detect_units" not in raw_p:
            p["auto_detect_units"] = False
    def _canon_sculpt(result, _raw):
        p = result["parameters"]
        if p["operation"] in {"UPDATE_LAYER", "REMOVE_LAYER"} and not p.get("layer_name"):
            raise ValueError(f"sculpt_layer_ops {p['operation']} requires layer_name")
    return {"cad_import_ops": _canon_cad, "sculpt_layer_ops": _canon_sculpt}


def v27_world_references(operation):
    if operation.get("kind") == "crowd_navmesh_sim":
        t = operation.get("parameters", {}).get("terrain_object")
        if isinstance(t, str) and t.strip():
            return [t]
    return []
