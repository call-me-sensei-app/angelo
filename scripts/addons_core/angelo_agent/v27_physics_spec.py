# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts & real-world physical constants for v2.7.0 Unified Multi-Physics & Material Destruction (NO_NUMPY_OK)."""

from .action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    stated,
    text,
)
from .studios.airflow.spec import (
    AIRFLOW_CONFIG_SCHEMA,
    AIRFLOW_OPERATIONS,
    MAX_RECIPE_NODES,
    collect_airflow_references,
)

# Cited engineering & textile material properties (SI units: kg/m^3, MPa, dimensionless strain/friction/restitution).
MULTIPHYSICS_MATERIALS = {
    "SILK_CHIFFON": {"density": 1300.0, "stiffness": 0.65, "bend": 0.08, "tear_strain": 0.22, "friction": 0.25, "restitution": 0.05},
    "COTTON_DENIM": {"density": 1520.0, "stiffness": 0.90, "bend": 0.35, "tear_strain": 0.16, "friction": 0.52, "restitution": 0.04},
    "HUMAN_HAIR": {"density": 1320.0, "stiffness": 0.94, "bend": 0.28, "tear_strain": 0.38, "friction": 0.22, "restitution": 0.06},
    "NYLON_ROPE": {"density": 1140.0, "stiffness": 0.96, "bend": 0.18, "tear_strain": 0.25, "friction": 0.38, "restitution": 0.10},
    "STEEL_CABLE": {"density": 7850.0, "stiffness": 0.998, "bend": 0.65, "tear_strain": 0.06, "friction": 0.30, "restitution": 0.25},
    "SILICONE_RUBBER": {"density": 1150.0, "stiffness": 0.55, "bend": 0.45, "tear_strain": 1.80, "friction": 0.72, "restitution": 0.42},
    "OAK_RIGID_BLOCK": {"density": 720.0, "stiffness": 0.99, "bend": 0.95, "tear_strain": 0.02, "friction": 0.45, "restitution": 0.28},
}

FRACTURE_MATERIALS = {
    "WOOD_SPLINTERS": {
        "density": 550.0, "tensile_mpa": 2.8, "restitution": 0.24, "friction": 0.48,
        "anisotropy": (0.18, 0.18, 1.0),
    },
    "GLASS_RADIAL": {
        "density": 2500.0, "tensile_mpa": 33.0, "restitution": 0.35, "friction": 0.22,
        "anisotropy": (1.0, 1.0, 1.0),
    },
    "CONCRETE_RUBBLE": {
        "density": 2400.0, "tensile_mpa": 3.2, "restitution": 0.15, "friction": 0.62,
        "anisotropy": (0.95, 1.0, 0.85),
    },
    "VORONOI_UNIFORM": {
        "density": 2200.0, "tensile_mpa": 5.0, "restitution": 0.18, "friction": 0.55,
        "anisotropy": (1.0, 1.0, 1.0),
    },
}

MULTIPHYSICS_SOLVER_MODES = ("AUTO", "FAST_XPBD", "IPC_EXACT", "JOLT")
MULTIPHYSICS_OPERATIONS = ("SIMULATE", "BAKE_WORLD", "INSPECT_JOLT") + tuple(
    op for op in AIRFLOW_OPERATIONS if op != "SIMULATE"
)
MULTIPHYSICS_BAKE_MODES = ("KEYFRAMES", "POINT_CACHE", "APPLY_FRAME")
FRACTURE_SOLVER_MODES = ("AUTO", "JOLT", "BALLISTIC")
MULTIPHYSICS_SOFT_PRESETS = (
    "SQUISHY_RUBBER", "SOFT_JELLY", "FIRM_FOAM", "STIFF_SILICONE",
    "GUMMY_BEAR", "FLESH_TISSUE", "PLUSH_CUSHION", "BOUNCY_BALL",
)
MULTIPHYSICS_ZONE_MODES = ("UNIFORM", "ANATOMICAL")

_MP_FABRIC_ZONE_SCHEMA = obj({
    "vertex_group": text(64),
    "fabric_preset": nullable(text(64)),
    "stiffness_scale": number(0.05, 10.0, 1.0),
    "bend_scale": number(0.05, 10.0, 1.0),
    "friction": nullable(number(0.01, 1.5)),
}, required=("vertex_group",))

_PATCH_EXPR_ITEM = {
    "type": "object", "properties": {}, "maxProperties": 12,
    "additionalProperties": {"oneOf": [
        number(-1000000, 1000000), text(64), array(text(64), 0, 8), array(array(number(-1000000, 1000000), 2, 2), 0, 16),
    ]},
}
_PATCH_VAL = {"oneOf": [
    {"type": "boolean"}, number(-1000000, 1000000), text(256),
    array(number(-1000000, 1000000), 1, 6), array(_PATCH_EXPR_ITEM, 0, MAX_RECIPE_NODES), {"type": "null"},
]}
_PATCH_PARAM_MAP = {
    "type": "object", "properties": {}, "additionalProperties": _PATCH_VAL,
    "maxProperties": 32,
}
_PATCH_NODE_SCHEMA = stated(obj({
    "id": text(64),
    "type": text(48),
    "label": text(64),
    "muted": {"type": "boolean"},
    "position": array(number(-1e5, 1e5), 2, 2),
    "params": _PATCH_PARAM_MAP,
}, required=("id",)))
_PATCH_UPDATE_NODE_SCHEMA = stated(obj({
    "id": text(64),
    "label": text(64),
    "muted": {"type": "boolean"},
    "position": array(number(-1e5, 1e5), 2, 2),
    "params": _PATCH_PARAM_MAP,
}, required=("id",)))
_PATCH_LINK_SCHEMA = obj({
    "from_node": text(64),
    "from_socket": text(48),
    "to_node": text(64),
    "to_socket": text(48),
}, required=("from_node", "from_socket", "to_node", "to_socket"))
_PIPELINE_PATCH_SCHEMA = stated(obj({
    "expected_revision": integer(1, 1000000),
    "add_nodes": array(_PATCH_NODE_SCHEMA, 0, 64),
    "update_nodes": array(_PATCH_UPDATE_NODE_SCHEMA, 0, 64),
    "remove_nodes": array(text(64), 0, 64),
    "add_links": array(_PATCH_LINK_SCHEMA, 0, 128),
    "remove_links": array(_PATCH_LINK_SCHEMA, 0, 128),
    "set_params": {
        "type": "object", "properties": {}, "additionalProperties": _PATCH_PARAM_MAP,
        "maxProperties": 64,
    },
}, required=()))

MULTIPHYSICS_SCHEMA = obj({
    "operation": enum(MULTIPHYSICS_OPERATIONS, "SIMULATE"),
    "cloth_objects": array(text(64), 0, 16, []),
    "strand_objects": array(text(64), 0, 16, []),
    "rigid_objects": array(text(64), 0, 16, []),
    "soft_body_objects": array(text(64), 0, 16, []),
    "colliders": array(text(64), 0, 16, []),
    "armature": nullable(text(64)),
    "soft_region_group": nullable(text(64)),
    "material_preset": enum(tuple(MULTIPHYSICS_MATERIALS.keys()), "COTTON_DENIM"),
    "soft_body_preset": enum(MULTIPHYSICS_SOFT_PRESETS, "GUMMY_BEAR"),
    "fabric_zone_mode": enum(MULTIPHYSICS_ZONE_MODES, "UNIFORM"),
    "fabric_zones": array(_MP_FABRIC_ZONE_SCHEMA, 0, 16, []),
    "measure_gap_metrics": boolean(False),
    "solver_mode": enum(MULTIPHYSICS_SOLVER_MODES, "AUTO"),
    "bake_mode": nullable(enum(MULTIPHYSICS_BAKE_MODES, "KEYFRAMES")),
    "bonded_destruction": boolean(False),
    "glue_strength_mpa": nullable(number(0.01, 200.0)),
    "impact_point": nullable(array(number(-1e4, 1e4), 3, 3)),
    "impact_impulse_ns": number(0.0, 1e6, 0.0),
    "field_radius": number(0.05, 100.0, 1.8),
    "use_ccd": boolean(False),
    "decompose_concave": boolean(True),
    "cache_dir": nullable(text(260)),
    "pressure_pa": nullable(number(-1.0e5, 5.0e5)),
    "gas_stiffness_pa": nullable(number(0.0, 1.0e6)),
    "airflow": nullable(AIRFLOW_CONFIG_SCHEMA),
    "flow_frame": nullable(integer(1, 100000)),
    "strict_frame": nullable({"type": "boolean"}),
    "keep_for_render": nullable({"type": "boolean"}),
    "pipeline_patch": nullable(_PIPELINE_PATCH_SCHEMA),
    "result_id": nullable(text(64)),
    "compare_result_id": nullable(text(64)),
    "sync_node_tree": boolean(False),
    "frames": nullable(integer(1, 240, 16)),
    "substeps": nullable(integer(1, 16, 4)),
    "gravity_z": number(-30.0, 30.0, -9.81),
    "enable_tearing": boolean(False),
    "tear_strain_override": nullable(number(0.04, 5.0)),
    "wind_vec": array(number(-50.0, 50.0), 3, 3, [0.0, 0.0, 0.0]),
    "ground_z": nullable(number(-1000.0, 1000.0, 0.0)),
    "bake_keyframes": boolean(True),
}, required=())

MATERIAL_FRACTURE_SCHEMA = obj({
    "material_type": enum(tuple(FRACTURE_MATERIALS.keys()), "CONCRETE_RUBBLE"),
    "solver_mode": enum(FRACTURE_SOLVER_MODES, "AUTO"),
    "shard_count": integer(3, 64, 14),
    "seed": integer(0, 100000, 13),
    "impact_point": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.5]),
    "impact_impulse_ns": number(0.0, 1e6, 450.0),
    "field_radius": number(0.05, 100.0, 1.8),
    "glue_strength_mpa": nullable(number(0.01, 200.0)),
    "sim_frames": integer(0, 120, 12),
    "ground_z": number(-1000.0, 1000.0, 0.0),
    "explode_preview": number(0.0, 1.0, 0.02),
    "separate_shards": boolean(False),
    "bake_keyframes": boolean(False),
}, required=("material_type",))

V27_PHYSICS_SCHEMAS = {
    "multiphysics_coupled_sim": MULTIPHYSICS_SCHEMA,
    "material_fracture_sim": MATERIAL_FRACTURE_SCHEMA,
}
V27_PHYSICS_SCENE_KINDS = frozenset({"multiphysics_coupled_sim"})
V27_PHYSICS_MUTATIONS = {
    "multiphysics_coupled_sim": ("object", "transforms", "mesh", "curve", "animation"),
    "material_fracture_sim": ("object", "mesh", "animation"),
}
V27_PHYSICS_GEOMETRY_KEEPS = frozenset(V27_PHYSICS_SCHEMAS.keys())
V27_PHYSICS_NOTES = {
    "multiphysics_coupled_sim": (
        "multiphysics_coupled_sim: Metal/CUDA/HIP/CPU solver coupling Exact IPC cloth/soft-bodies/inflatables, "
        "XPBD strands, Jolt 5.6 6-DOF rigids & bonded destruction (BAKE_WORLD|INSPECT_JOLT, solver_mode=JOLT|"
        "IPC_EXACT|FAST_XPBD|AUTO, bake_mode=KEYFRAMES|POINT_CACHE|APPLY_FRAME), and two-way Eulerian airflow + "
        "Pipeline IR (airflow={preset,nozzles,recipes,flow_view_mode}, operation=SIMULATE|CONFIGURE|DOMAIN_PREVIEW|"
        "INSPECT_FLOW|INSPECT_RECIPE|BAKE_FLOW_VIEW|CLEAR_FLOW_VIEW|INSPECT_PIPELINE|VALIDATE_PIPELINE|"
        "PLAN_SIMULATION|PATCH_PIPELINE|INSPECT_RESULT|COMPARE_RESULTS|RESTORE_RESULT)."
    ),
    "material_fracture_sim": (
        "material_fracture_sim: material-aware 3D fracturing (wood splinters, radial glass, concrete rubble, "
        "Voronoi) with Jolt 5.6.0 bonded stress/glue destruction (solver_mode='AUTO'|'JOLT'|'BALLISTIC'), "
        "shard-to-shard convex collisions, interior UVs, and optional keyframed shard output."
    ),
}


def v27_physics_spec_rules():
    def _canon_mp(result, raw):
        p = result["parameters"]
        op = str(p.get("operation") or "SIMULATE").upper()
        sm = str(p.get("solver_mode") or "AUTO").upper()
        if op == "INSPECT_JOLT":
            return
        if op == "BAKE_WORLD":
            if sm not in ("AUTO", "JOLT"):
                raise ValueError(
                    f"multiphysics_coupled_sim: operation='BAKE_WORLD' requires solver_mode='JOLT' or 'AUTO' (got {sm!r})"
                )
            if p.get("bake_mode") is None:
                p["bake_mode"] = "POINT_CACHE"
            return
        if op != "SIMULATE":
            return
        # SIMULATE defaults & cross-solver invariants
        cloths = p.get("cloth_objects", ())
        strands = p.get("strand_objects", ())
        rigids = p.get("rigid_objects", ())
        softs = p.get("soft_body_objects", ())
        total = len(cloths) + len(strands) + len(rigids) + len(softs)
        air = p.get("airflow")
        if total == 0 and air is not None and isinstance(air, dict) and not bool(air.get("enabled", True)):
            raise ValueError(
                "multiphysics_coupled_sim requires at least one cloth, strand, rigid, soft-body object, or enabled airflow"
            )
        if p.get("frames") is None:
            p["frames"] = 16
        if p.get("substeps") is None:
            p["substeps"] = 4
        if p.get("bake_mode") is None:
            p["bake_mode"] = "KEYFRAMES" if p.get("bake_keyframes", True) else "APPLY_FRAME"
        if str(p.get("bake_mode") or "").upper() == "POINT_CACHE":
            raise ValueError(
                "multiphysics_coupled_sim: bake_mode='POINT_CACHE' writes Blender RigidBodyWorld .bphys files "
                "and requires operation='BAKE_WORLD'; use bake_mode='KEYFRAMES' or 'APPLY_FRAME' for SIMULATE"
            )
        if sm == "JOLT":
            if cloths or softs or strands:
                raise ValueError(
                    "multiphysics_coupled_sim: solver_mode='JOLT' is rigid-body only and does not couple "
                    "cloth_objects, soft_body_objects, or strand_objects; use solver_mode='FAST_XPBD' for "
                    "coupled rigid+deformable or run Jolt separately"
                )
            if not rigids:
                raise ValueError("multiphysics_coupled_sim: solver_mode='JOLT' requires rigid_objects (or operation='BAKE_WORLD')")
        if p.get("ground_z") is None and (cloths or softs or strands):
            p["ground_z"] = 0.0
    return {"multiphysics_coupled_sim": _canon_mp}


def v27_physics_references(operation):
    if operation.get("kind") == "multiphysics_coupled_sim":
        p = operation.get("parameters", {})
        refs = []
        for k in ("cloth_objects", "strand_objects", "rigid_objects", "soft_body_objects", "colliders"):
            refs.extend(h for h in p.get(k, ()) if isinstance(h, str) and h.strip())
        arm = p.get("armature")
        if isinstance(arm, str) and arm.strip():
            refs.append(arm)
        refs.extend(collect_airflow_references(p.get("airflow")))
        return refs
    return []
