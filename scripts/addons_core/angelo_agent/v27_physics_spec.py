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
    text,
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

MULTIPHYSICS_SCHEMA = obj({
    "cloth_objects": array(text(64), 0, 16, []),
    "strand_objects": array(text(64), 0, 16, []),
    "rigid_objects": array(text(64), 0, 16, []),
    "soft_body_objects": array(text(64), 0, 16, []),
    "material_preset": enum(tuple(MULTIPHYSICS_MATERIALS.keys()), "COTTON_DENIM"),
    "frames": integer(1, 240, 16),
    "substeps": integer(1, 16, 4),
    "gravity_z": number(-30.0, 30.0, -9.81),
    "enable_tearing": boolean(False),
    "tear_strain_override": nullable(number(0.04, 5.0)),
    "wind_vec": array(number(-50.0, 50.0), 3, 3, [0.0, 0.0, 0.0]),
    "ground_z": number(-1000.0, 1000.0, 0.0),
    "bake_keyframes": boolean(True),
}, required=("frames",))

MATERIAL_FRACTURE_SCHEMA = obj({
    "material_type": enum(tuple(FRACTURE_MATERIALS.keys()), "CONCRETE_RUBBLE"),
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
}, required=("material_type",))

V27_PHYSICS_SCHEMAS = {
    "multiphysics_coupled_sim": MULTIPHYSICS_SCHEMA,
    "material_fracture_sim": MATERIAL_FRACTURE_SCHEMA,
}
V27_PHYSICS_SCENE_KINDS = frozenset({"multiphysics_coupled_sim"})
V27_PHYSICS_MUTATIONS = {
    "multiphysics_coupled_sim": ("object", "transforms", "mesh", "curve", "animation"),
    "material_fracture_sim": ("object", "mesh"),
}
V27_PHYSICS_GEOMETRY_KEEPS = frozenset(V27_PHYSICS_SCHEMAS.keys())
V27_PHYSICS_NOTES = {
    "multiphysics_coupled_sim": (
        "multiphysics_coupled_sim: unified Metal/CPU multi-physics solver coupling multi-layer cloth "
        "(with strain-threshold tearing), XPBD hair/rope/cable strands, soft bodies, and 6-DOF rigid bodies."
    ),
    "material_fracture_sim": (
        "material_fracture_sim: material-aware 3D fracturing (wood splinters, radial glass, concrete rubble, "
        "Voronoi) with stress/glue bond graph, interior UVs, field triggers, and rigid-body ballistic simulation."
    ),
}


def v27_physics_spec_rules():
    def _canon_mp(result, _raw):
        p = result["parameters"]
        total = (len(p.get("cloth_objects", ())) + len(p.get("strand_objects", ()))
                 + len(p.get("rigid_objects", ())) + len(p.get("soft_body_objects", ())))
        if total == 0:
            raise ValueError("multiphysics_coupled_sim requires at least one cloth, strand, rigid, or soft-body object")
    return {"multiphysics_coupled_sim": _canon_mp}


def v27_physics_references(operation):
    if operation.get("kind") == "multiphysics_coupled_sim":
        p = operation.get("parameters", {})
        refs = []
        for k in ("cloth_objects", "strand_objects", "rigid_objects", "soft_body_objects"):
            refs.extend(h for h in p.get(k, ()) if isinstance(h, str) and h.strip())
        return refs
    return []
