# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for v3.0.0 GPU Volumetric Smoke/Fire, PBF Coupled Liquids & Field-Driven Particles (NO_NUMPY_OK)."""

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
from .mograph_fields_spec import FIELD_ENTRY_SCHEMA

SMOKE_FIRE_SCHEMA = obj({
    "sim_mode": enum(("SMOKE", "FIRE_EXPLOSION", "STEAM_PLUME"), "FIRE_EXPLOSION"),
    "grid_res": integer(8, 128, 18),
    "domain_size_m": number(0.5, 100.0, 4.0),
    "frames": integer(1, 240, 14),
    "buoyancy": number(0.0, 20.0, 3.8),
    "vorticity": number(0.0, 10.0, 1.8),
    "fuel_rate": number(0.0, 10.0, 1.6),
    "cooling_rate": number(0.01, 2.0, 0.25),
    "emitter_pos": array(number(-1e3, 1e3), 3, 3, [0.0, 0.0, 0.35]),
    "emitter_radius": number(0.05, 50.0, 0.45),
    "domain_name": text(64, "Angelo_SmokeFire"),
    "material_blackbody": nullable(boolean(True)),
    "vdb_export_path": nullable(text(512)),
}, required=("sim_mode",))

LIQUID_SIM_SCHEMA = obj({
    "operation": enum(("SIMULATE", "INSPECT_APIC"), "SIMULATE"),
    "solver_mode": enum(("AUTO", "PBF", "APIC_SPARSE"), "AUTO"),
    "preset": enum(("CUSTOM", "WATER_SPLASH", "ESPRESSO_POUR", "HONEY_DRIP", "MILK_POUR", "CHAMPAGNE_FIZZ"), "CUSTOM"),
    "quality_tier": enum(("CUSTOM", "DRAFT", "PREVIEW", "FINAL", "HERO"), "CUSTOM"),
    "emitter_mode": nullable(enum(("BLOCK", "POUR_STREAM"))),
    "container_profile": nullable(enum(("NONE", "ESPRESSO_CUP", "TUMBLER_GLASS", "BOWL"))),
    "spawn_container": boolean(False),
    "particle_count": nullable(integer(16, 5000000)),
    "frames": nullable(integer(1, 600)),
    "frame_start": integer(1, 10000, 1),
    "substeps": integer(1, 16, 2),
    "max_substeps": integer(1, 256, 48),
    "cell_size_m": nullable(number(0.0002, 0.25)),
    "max_tiles": nullable(integer(64, 32768)),
    "particles_per_cell": integer(1, 16, 8),
    "mgpcg_max_iters": nullable(integer(4, 100)),
    "rest_density": nullable(number(100.0, 5000.0)),
    "viscosity": number(0.0, 1.0, 0.04),
    "kinematic_viscosity": nullable(number(0.0, 0.05)),
    "surface_tension": nullable(number(0.0, 0.2)),
    "smoothing_radius": number(0.001, 2.0, 0.24),
    "domain_bounds": nullable(array(number(-100.0, 100.0), 6, 6)),
    "inflow_pos": nullable(array(number(-100.0, 100.0), 3, 3)),
    "inflow_radius_m": nullable(number(0.0005, 2.0)),
    "inflow_vel": nullable(array(number(-50.0, 50.0), 3, 3)),
    "flow_rate_ml_s": nullable(number(0.01, 50000.0)),
    "flutter": nullable(number(0.0, 0.35)),
    "inflow_start_frame": nullable(integer(1, 10000)),
    "inflow_end_frame": nullable(integer(1, 10000)),
    "collider_objects": array(text(64), 0, 16, []),
    "coupled_rigid_objects": array(text(64), 0, 16, []),
    "coupled_cloth_objects": array(text(64), 0, 16, []),
    "surface_mesh": boolean(True),
    "cache_sequence": boolean(False),
    "output_dir": nullable(text(512)),
    "backend": enum(("AUTO", "METAL", "CUDA", "HIP", "ONEAPI", "CPU"), "AUTO"),
    "liquid_name": text(64, "Angelo_Liquid"),
    "alias": nullable(text(64)),
}, required=())

FIELD_PARTICLE_SCHEMA = obj({
    "emitter_object": nullable(text(64)),
    "particle_count": integer(8, 131072, 160),
    "frames": integer(1, 480, 20),
    "lifetime_frames": integer(2, 480, 24),
    "initial_speed": number(0.0, 50.0, 1.4),
    "gravity_z": number(-30.0, 30.0, -9.81),
    "drag": number(0.0, 5.0, 0.08),
    "fields": array(FIELD_ENTRY_SCHEMA, 0, 12, []),
    "collider_objects": array(text(64), 0, 16, []),
    "instance_object": nullable(text(64)),
    "system_name": text(64, "Angelo_Particles"),
    "seed": integer(0, 100000, 41),
}, required=("particle_count",))

V30_FLUIDS_SCHEMAS = {
    "fluid_smoke_fire_sim": SMOKE_FIRE_SCHEMA,
    "fluid_liquid_sim": LIQUID_SIM_SCHEMA,
    "field_particle_sim": FIELD_PARTICLE_SCHEMA,
}
V30_FLUIDS_SCENE_KINDS = frozenset(V30_FLUIDS_SCHEMAS.keys())
V30_FLUIDS_MUTATIONS = {
    "fluid_smoke_fire_sim": ("object", "mesh", "materials", "modifiers"),
    "fluid_liquid_sim": ("object", "mesh", "materials", "modifiers"),
    "field_particle_sim": ("object", "mesh", "modifiers"),
}
V30_FLUIDS_GEOMETRY_KEEPS = frozenset(V30_FLUIDS_SCHEMAS.keys())
V30_FLUIDS_NOTES = {
    "fluid_smoke_fire_sim": "fluid_smoke_fire_sim: sparse 3D Semi-Lagrangian Navier-Stokes + vorticity confinement + combustion solver with Principled Volume blackbody shading.",
    "fluid_liquid_sim": "fluid_liquid_sim: cross-platform GPU/CPU liquid simulator supporting PBF/SPH and Sparse 8x8x8-Tiled APIC (up to 5M particles, MGPCG coupled surface tension, continuous pour inflow, arbitrary mesh/lathe colliders, animated .usdc surface meshing, and Espresso/Water/Honey/Milk/Champagne presets).",
    "field_particle_sim": "field_particle_sim: universal-field-driven particle simulation with gravity, drag, BVH collider bounce, and point-cloud / instanced rendering.",
}


def v30_fluids_spec_rules():
    def _canon_liq(result, _raw):
        b = result["parameters"].get("domain_bounds")
        if b is not None and (b[3] <= b[0] or b[4] <= b[1] or b[5] <= b[2]):
            raise ValueError("fluid_liquid_sim domain_bounds max must exceed min on all axes")
    return {"fluid_liquid_sim": _canon_liq}


def v30_fluids_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    refs = []
    if kind in {"fluid_liquid_sim", "field_particle_sim"}:
        for k in ("collider_objects", "coupled_rigid_objects", "coupled_cloth_objects"):
            refs.extend(h for h in p.get(k, ()) if isinstance(h, str) and h.strip())
    if kind == "field_particle_sim":
        for k in ("emitter_object", "instance_object"):
            if isinstance(p.get(k), str) and p[k].strip():
                refs.append(p[k])
    return refs
