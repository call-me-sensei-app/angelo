# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts & parameter-hash utilities for Unified Simulation Cache & Whitewater (NO_NUMPY_OK)."""

import hashlib
import json

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

CACHE_DOMAINS = ("SMOKE", "LIQUID", "CLOTH", "MPM", "HAIR", "FRACTURE", "ALL")
CACHE_OPERATIONS = ("INSPECT", "CLEAR", "RELOCATE", "VERIFY", "QUEUE_BAKE")

SIM_CACHE_MANAGE_SCHEMA = obj({
    "operation": enum(CACHE_OPERATIONS, "INSPECT"),
    "domain": enum(CACHE_DOMAINS, "ALL"),
    "cache_dir": nullable(text(512)),
    "target_dir": nullable(text(512)),
    "sim_name": nullable(text(64)),
    "expected_hash": nullable(text(64)),
    "offload_server": boolean(False),
}, required=("operation",))

FLUID_WHITEWATER_SCHEMA = obj({
    "liquid_object": text(64, "Angelo_Liquid"),
    "whitewater_name": text(64, "Angelo_Whitewater"),
    "max_particles": integer(64, 131072, 4096),
    "advect_steps": integer(1, 16, 4),
    "trapped_air_thresh": number(0.05, 5.0, 0.45),
    "wave_crest_thresh": number(0.05, 5.0, 0.25),
    "kinetic_thresh": number(0.05, 20.0, 0.35),
    "foam_buoyancy": number(0.0, 5.0, 1.2),
    "drag": number(0.0, 1.0, 0.25),
    "backend": enum(("AUTO", "METAL", "CUDA", "HIP", "ONEAPI", "CPU"), "AUTO"),
}, required=("liquid_object",))

FLUID_VDB_SEQUENCE_SCHEMA = obj({
    "domain_name": text(64, "Angelo_SmokeFire_Seq"),
    "sim_mode": enum(("SMOKE", "FIRE_EXPLOSION", "STEAM_PLUME"), "FIRE_EXPLOSION"),
    "grid_res": integer(8, 128, 32),
    "domain_size_m": number(0.5, 100.0, 3.0),
    "frames": integer(2, 240, 24),
    "frame_start": integer(1, 10000, 1),
    "buoyancy": number(0.0, 20.0, 3.6),
    "vorticity": number(0.0, 10.0, 1.6),
    "fuel_rate": number(0.0, 10.0, 1.5),
    "cooling_rate": number(0.01, 2.0, 0.25),
    "emitter_pos": array(number(-1e3, 1e3), 3, 3, [0.0, 0.0, 0.35]),
    "emitter_radius": number(0.05, 50.0, 0.42),
    "output_dir": nullable(text(512)),
    "material_blackbody": boolean(True),
}, required=("sim_mode",))

SIM_CACHE_SCHEMAS = {
    "sim_cache_manage": SIM_CACHE_MANAGE_SCHEMA,
    "fluid_whitewater_sim": FLUID_WHITEWATER_SCHEMA,
    "fluid_vdb_sequence": FLUID_VDB_SEQUENCE_SCHEMA,
}
SIM_CACHE_SCENE_KINDS = frozenset(SIM_CACHE_SCHEMAS.keys())
SIM_CACHE_MUTATIONS = {
    "sim_cache_manage": ("scene",),
    "fluid_whitewater_sim": ("object", "mesh", "materials"),
    "fluid_vdb_sequence": ("object", "volume", "materials"),
}
SIM_CACHE_GEOMETRY_KEEPS = frozenset(SIM_CACHE_SCHEMAS.keys())
SIM_CACHE_NOTES = {
    "sim_cache_manage": "sim_cache_manage: inspect disk caches across Cloth/Smoke/Liquid/MPM/Hair/Fracture, check staleness hashes, clear/relocate cache, or queue local/angelo-server bakes.",
    "fluid_whitewater_sim": "fluid_whitewater_sim: emit and advect secondary Foam, Spray, and Bubble whitewater particles from a PBF liquid simulation on GPU/CPU with distinct foam/spray shaders.",
    "fluid_vdb_sequence": "fluid_vdb_sequence: simulate and stream an animated per-frame sparse OpenVDB sequence (frame_####.vdb) wired into a live Blender Volume sequence object.",
}


def compute_params_hash(domain, params):
    """Deterministic SHA-256 fingerprint (16 hex chars) for simulation staleness checks."""
    canonical = json.dumps({"domain": str(domain).upper(), "params": params or {}}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
