# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts, real-world elastomer presets, and schemas for Unified Cloth & Soft-Body Physics.

Imports NO ``bpy`` and NO ``numpy`` (``NO_NUMPY_OK``).
"""

from dataclasses import dataclass

from .action_schema_types import (
    NULLABLE_POINTER,
    POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)
from .cloth_fabric_library import FABRIC_PRESETS
from .ui_text import n_

NULLABLE_TEXT = nullable(text(256))


@dataclass(frozen=True)
class SoftBodyMaterialSpec:
    """Cited real-world isotropic hyperelastic material parameters for volumetric tetrahedral simulation."""

    key: str
    label: str
    density_kg_m3: float       # ISO 1183 / ASTM D792 bulk density (kg/m^3)
    youngs_modulus_pa: float   # ASTM D412 / D638 tensile modulus E (Pa)
    poisson_ratio: float       # Dimensionless lateral contraction ratio (0.0 .. 0.49)
    damping: float             # Viscous velocity damping coefficient
    citation: str


SOFT_BODY_SPECS = {
    "SQUISHY_RUBBER": SoftBodyMaterialSpec(
        "SQUISHY_RUBBER", n_("Squishy Rubber"), 1100.0, 4.5e4, 0.46, 0.14,
        "Soft natural latex elastomer (Shore 00-35, ASTM D412 / D2240)",
    ),
    "SOFT_JELLY": SoftBodyMaterialSpec(
        "SOFT_JELLY", n_("Soft Jelly"), 1040.0, 1.2e4, 0.48, 0.18,
        "Hydrogel / ballistic gelatin tissue analog (E ~12 kPa, nearly incompressible)",
    ),
    "FIRM_FOAM": SoftBodyMaterialSpec(
        "FIRM_FOAM", n_("Firm Foam"), 85.0, 1.8e5, 0.28, 0.26,
        "Closed-cell EVA / polyurethane cushion foam (ASTM D3574)",
    ),
    "STIFF_SILICONE": SoftBodyMaterialSpec(
        "STIFF_SILICONE", n_("Stiff Silicone"), 1180.0, 6.5e5, 0.47, 0.12,
        "Platinum-cure Shore A-40 silicone elastomer (ASTM D412)",
    ),
}

SOFT_BODY_PRESETS = tuple(SOFT_BODY_SPECS.keys())
SOFT_BODY_UI_CHOICES = tuple((k, SOFT_BODY_SPECS[k].label) for k in SOFT_BODY_PRESETS)

DEFORMABLE_ROLES = ("CLOTH", "SOFT_BODY")
DEFORMABLE_OPS = ("SIMULATE_TIMELINE", "STEP_FRAME", "RESET_REST")
DEFORMABLE_BAKE_MODES = ("APPLY_FRAME", "SHAPE_KEYS", "POINT_CACHE_PC2")
DEFORMABLE_INIT_MODES = ("ADAPTIVE", "INERTIAL", "GRAVITY")
DEFORMABLE_COMPUTE_BACKENDS = ("AUTO", "METAL", "CUDA", "HIP", "ONEAPI", "ACCELERATE", "CPU", "NUMPY")
DEFORMABLE_OPTIMIZER_MODES = ("AUTO", "NEURAL", "ANALYTICAL")

ATTR_TORN_FACE = "angelo_torn"
TEAR_MOD_NAME = "Angelo_TearMask"
TEAR_NG_NAME = "Angelo_TearMask_GN"
CACHE_MOD_NAME = "Angelo_SimCache"
DEFORMABLE_META_PROP = "angelo_deformable_sim"
DEFORMABLE_REST_SK = "Angelo_SimRest"

DEFORMABLE_SIM_SCHEMA = obj({
    "operation": enum(DEFORMABLE_OPS, "SIMULATE_TIMELINE"),
    "role": enum(DEFORMABLE_ROLES, "CLOTH"),
    "colliders": array(POINTER, 0, 12, []),
    "coupled_targets": array(POINTER, 0, 8, []),
    "pin_target": NULLABLE_POINTER,
    "pin_group": NULLABLE_TEXT,
    "stiffness_group": NULLABLE_TEXT,
    "density_group": NULLABLE_TEXT,
    "bending_group": NULLABLE_TEXT,
    "soft_attach": boolean(False),
    "attach_stiffness": number(10.0, 10000.0, 600.0),
    "attach_max_force_n": number(0.0, 200.0, 0.0),
    "fabric_preset": enum((*FABRIC_PRESETS, "AUTO"), "AUTO"),
    "soft_body_preset": enum(SOFT_BODY_PRESETS, "SQUISHY_RUBBER"),
    "tet_resolution": integer(2, 10, 4),
    "frames": integer(1, 240, 24),
    "substeps": integer(1, 40, 4),
    "iterations": integer(2, 32, 6),
    "chebyshev_rho": number(0.0, 0.992, 0.0),
    "strain_limit": number(0.0, 2.0, 0.0),
    "local_sleep_steps": integer(0, 36000, 0),
    "crossing_repair": boolean(False),
    "init_mode": enum(DEFORMABLE_INIT_MODES, "ADAPTIVE"),
    "gravity_z": number(-30.0, 30.0, -9.81),
    "air_damping": nullable(number(0.0, 0.95)),
    "wind_strength": number(0.0, 50.0, 0.0),
    "wind_dir": array(number(-1.0, 1.0), 3, 3, [0.0, 1.0, 0.0]),
    "preserve_rest_shape": boolean(True),
    "body_thickness_mm": nullable(number(0.5, 25.0)),
    "self_collision": boolean(True),
    "enable_dat": boolean(True),
    "joint_body_dat": boolean(True),
    "dat_gamma": number(0.5, 0.98, 0.85),
    "stitch_stiffness": number(10.0, 5000.0, 400.0),
    "enable_plasticity": boolean(False),
    "yield_strain": number(0.02, 1.0, 0.12),
    "plastic_flow_rate": number(0.05, 1.0, 0.35),
    "enable_tearing": boolean(False),
    "tear_stretch_ratio": number(1.15, 5.0, 1.65),
    "bake_mode": enum(DEFORMABLE_BAKE_MODES, "APPLY_FRAME"),
    "compute_backend": enum(DEFORMABLE_COMPUTE_BACKENDS, "AUTO"),
    "optimizer_mode": enum(DEFORMABLE_OPTIMIZER_MODES, "AUTO"),
    "weights_npz_path": NULLABLE_TEXT,
    "weights_sha256": NULLABLE_TEXT,
}, required=("operation",))

DEFORMABLE_SCHEMAS = {
    "deformable_physics_sim": DEFORMABLE_SIM_SCHEMA,
}

DEFORMABLE_KINDS = frozenset(DEFORMABLE_SCHEMAS)

DEFORMABLE_MUTATIONS = {
    "deformable_physics_sim": ("object", "mesh", "modifiers"),
}

DEFORMABLE_NOTES = {
    "deformable_physics_sim": (
        "deformable_physics_sim: runs unified incremental-potential cloth and volumetric tetrahedral "
        "soft-body physics with swept Divide-and-Truncate (DAT) separating-plane contact truncation, moving "
        "collider Joint DAT, coupled multi-layer self-collision with cloth-to-cloth friction and optional "
        "self-crossing repair, Chebyshev acceleration, optional unilateral active-set strain limiting "
        "(strain_limit > 1.0 or 0.0 to disable), opt-in deterministic local sleep (local_sleep_steps 0 or 2..36000; "
        "active in ANALYTICAL optimizer_mode with static colliders, and requires >= 6 stationary substeps when self_collision=True), "
        "force-limited soft attachments (attach_max_force_n), loose-edge sewing springs, aerodynamic wind, "
        "vertex-group maps, permanent plasticity, visual Geometry Nodes tearing, optional safe .npz learned-step "
        "weights, and animated Shape Key or .pc2 Point Cache baking. AUTO uses each cloth mesh's fabric settings."
    ),
}


def canonical_deformable_sim(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if params["pin_target"] is not None and params["pin_target"] == target:
        raise ValueError("deformable_physics_sim pin_target must differ from target")
    if target in params["colliders"]:
        raise ValueError("deformable_physics_sim colliders must not include target")
    if target in params["coupled_targets"]:
        raise ValueError("deformable_physics_sim coupled_targets must not include target")
    if params["role"] == "COLLIDER":
        raise ValueError("deformable_physics_sim target role must be CLOTH or SOFT_BODY")
    sl = float(params.get("strain_limit", 0.0))
    if 0.0 < sl <= 1.0:
        raise ValueError("deformable_physics_sim strain_limit must be 0.0 (disabled) or > 1.0")
    lss = int(params.get("local_sleep_steps", 0))
    if lss == 1 or lss < 0 or lss > 36000:
        raise ValueError("deformable_physics_sim local_sleep_steps must be 0 (disabled) or in [2, 36000]")


def deformable_spec_rules():
    return {"deformable_physics_sim": canonical_deformable_sim}


def deformable_references(operation):
    if operation["kind"] not in DEFORMABLE_KINDS:
        return []
    params = operation["parameters"]
    refs = list(params.get("colliders") or ()) + list(params.get("coupled_targets") or ())
    if params.get("pin_target") is not None:
        refs.append(params["pin_target"])
    return refs


def deformable_written_extra(operation):
    if operation["kind"] not in DEFORMABLE_KINDS:
        return []
    return list(operation["parameters"].get("coupled_targets") or ())


def deformable_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind not in DEFORMABLE_KINDS:
        return v, e, f
    frames = max(1, min(240, int(params.get("frames", 24))))
    mult = max(2, min(16, frames // 4 + 1))
    return v * mult, e * mult, f * mult
