# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for Angelo v3.0.0 Pro Studio Pack: MLS-MPM, Wedge Dependency Graph, .angelo-asset, Procedural Poly Stack, Rail Sweep, Frustum Scatter & Anim Polish (NO_NUMPY_OK)."""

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

MPM_MATERIALS = ("SNOW", "WET_SAND", "MUD", "VISCOUS", "ELASTIC")
DIGITAL_ASSET_OPS = ("PACKAGE_ASSET", "INSTANTIATE_ASSET", "INSPECT_ASSET")
EDIT_POLY_OPS = ("TAG_SELECTION", "QUAD_CHAMFER", "WEIGHTED_NORMALS", "EXTRUDE_SELECTION")
SEL_CRITERIA = ("SHARP_EDGES", "TOP_FACES", "BOUNDARY_EDGES", "ALL_EDGES")
ANIM_POLISH_OPS = ("EULER_GIMBAL_FILTER", "MOTION_ARC_TRAIL", "POSE_LIBRARY_SAVE", "POSE_LIBRARY_APPLY", "SKIN_WEIGHT_TOOL")
WEIGHT_MODES = ("HAMMER", "PRUNE_AND_LOCK", "NORMALIZE_ALL")

MPM_CONTINUUM_SCHEMA = obj({
    "continuum_material": enum(MPM_MATERIALS, "SNOW"),
    "sim_name": text(64, "Angelo_MPM_Sim"),
    "particle_count": integer(32, 65536, 1024),
    "grid_res": integer(8, 64, 24),
    "frames": integer(1, 120, 12),
    "substeps": integer(1, 16, 6),
    "domain_size_m": number(0.5, 20.0, 3.0),
    "emitter_center": array(number(-1000.0, 1000.0), 3, 3, [0.0, 0.0, 1.2]),
    "emitter_radius": number(0.05, 5.0, 0.35),
    "initial_velocity": array(number(-50.0, 50.0), 3, 3, [0.0, 0.0, 0.0]),
    "youngs_modulus": number(100.0, 1e7, 1.4e5),
    "friction_angle_deg": number(5.0, 60.0, 32.0),
    "yield_stress": number(10.0, 1e6, 2000.0),
    "seed": integer(0, 100000, 42),
}, required=("continuum_material",))

WEDGE_DAG_SCHEMA = obj({
    "target_object": text(64),
    "wedge_param": text(64, "scale_z"),
    "wedge_values": array(number(-1000.0, 1000.0), 2, 16, [0.8, 1.0, 1.2, 1.5]),
    "output_dir": nullable(text(512)),
    "max_workers": integer(1, 8, 4),
    "use_cache": boolean(True),
}, required=("target_object", "wedge_param", "wedge_values"))

DIGITAL_ASSET_SCHEMA = obj({
    "operation": enum(DIGITAL_ASSET_OPS, "PACKAGE_ASSET"),
    "filepath": text(512),
    "source_object": nullable(text(64)),
    "instance_name": text(64, "AngeloAssetInstance"),
    "param_overrides": array(obj({
        "name": text(64),
        "value": number(-1e6, 1e6, 1.0),
    }, required=("name", "value")), 0, 32, []),
}, required=("operation", "filepath"))

EDIT_POLY_STACK_SCHEMA = obj({
    "operation": enum(EDIT_POLY_OPS, "QUAD_CHAMFER"),
    "selection_name": text(48, "EdgeSel_01"),
    "selection_criteria": enum(SEL_CRITERIA, "SHARP_EDGES"),
    "angle_deg": number(1.0, 179.0, 35.0),
    "chamfer_width_m": number(0.00005, 2.0, 0.04),
    "chamfer_segments": integer(1, 8, 2),
    "extrude_distance_m": number(-5.0, 5.0, 0.15),
    "keep_sharp": boolean(True),
}, required=("operation",))

MODULAR_RAIL_SCHEMA = obj({
    "path_points": array(array(number(-10000.0, 10000.0), 3, 3), 2, 64, [[0.0, 0.0, 0.0], [4.0, 0.0, 0.0], [4.0, 4.0, 0.0]]),
    "rail_name": text(64, "Angelo_ModularRail"),
    "segment_length_m": number(0.2, 20.0, 1.0),
    "rail_height_m": number(0.1, 20.0, 1.1),
    "rail_thickness_m": number(0.02, 2.0, 0.08),
    "post_radius_m": number(0.02, 1.0, 0.07),
    "corner_angle_deg": number(5.0, 175.0, 25.0),
    "add_end_caps": boolean(True),
}, required=())

FRUSTUM_SCATTER_SCHEMA = obj({
    "surface_object": text(64),
    "instance_object": nullable(text(64)),
    "camera_object": nullable(text(64)),
    "scatter_name": text(64, "Angelo_FrustumScatter"),
    "candidate_count": integer(16, 20000, 400),
    "min_spacing_m": number(0.05, 50.0, 0.4),
    "max_slope_deg": number(1.0, 90.0, 35.0),
    "frustum_margin": number(0.0, 0.5, 0.08),
    "max_distance_m": number(1.0, 5000.0, 200.0),
    "seed": integer(0, 100000, 17),
}, required=("surface_object",))

ANIM_POLISH_SCHEMA = obj({
    "operation": enum(ANIM_POLISH_OPS, "EULER_GIMBAL_FILTER"),
    "target_object": text(64),
    "frame_start": integer(-1000, 100000, 1),
    "frame_end": integer(-1000, 100000, 24),
    "step": integer(1, 16, 1),
    "pose_name": text(48, "Pose_01"),
    "pose_blend": number(0.0, 1.0, 1.0),
    "weight_mode": enum(WEIGHT_MODES, "PRUNE_AND_LOCK"),
    "prune_threshold": number(0.0, 0.25, 0.01),
    "max_influences": integer(1, 8, 4),
    "hammer_iterations": integer(1, 10, 2),
}, required=("operation", "target_object"))

PRO_DCC_SCHEMAS = {
    "mpm_continuum_sim": MPM_CONTINUUM_SCHEMA,
    "wedge_dependency_graph": WEDGE_DAG_SCHEMA,
    "digital_asset_package": DIGITAL_ASSET_SCHEMA,
    "edit_poly_stack": EDIT_POLY_STACK_SCHEMA,
    "modular_rail_sweep": MODULAR_RAIL_SCHEMA,
    "frustum_scatter": FRUSTUM_SCATTER_SCHEMA,
    "anim_polish_ops": ANIM_POLISH_SCHEMA,
}
PRO_DCC_SCENE_KINDS = frozenset({
    "mpm_continuum_sim", "wedge_dependency_graph", "digital_asset_package",
    "modular_rail_sweep", "frustum_scatter", "anim_polish_ops",
})
PRO_DCC_MUTATIONS = {
    "mpm_continuum_sim": ("scene", "object", "mesh"),
    "wedge_dependency_graph": ("scene", "object", "mesh"),
    "digital_asset_package": ("scene", "object", "mesh"),
    "edit_poly_stack": ("object", "mesh", "modifiers"),
    "modular_rail_sweep": ("scene", "object", "mesh"),
    "frustum_scatter": ("scene", "object", "mesh"),
    "anim_polish_ops": ("scene", "object", "mesh", "armature"),
}
PRO_DCC_GEOMETRY_KEEPS = frozenset(PRO_DCC_SCHEMAS.keys())
PRO_DCC_NOTES = {
    "mpm_continuum_sim": (
        "mpm_continuum_sim: native Metal/CUDA/C++17 MLS-MPM continuum physics solver for Snow (Stomakhin 2013), "
        "Wet Sand (Drucker-Prager), Mud (Von Mises), Viscous Fluid (Tait EOS) & Elastic-Plastic solids."
    ),
    "wedge_dependency_graph": (
        "wedge_dependency_graph: parallel parameter-wedging dependency graph with SHA-256 disk cache digests, "
        "ThreadPoolExecutor evaluation & JSON manifest output."
    ),
    "digital_asset_package": (
        "digital_asset_package: packages & instantiates portable .angelo-asset digital assets bundling "
        "mesh topology, Geometry Nodes interface parameters, materials & physics metadata."
    ),
    "edit_poly_stack": (
        "edit_poly_stack: non-destructive Procedural Poly stack with named sub-object selection attributes, "
        "procedural Quad Chamfer bevels, Face-Area Auto Weighted Normals & stackable extrusion."
    ),
    "modular_rail_sweep": (
        "modular_rail_sweep: rule-based parametric spline/polyline sweeper placing start/end caps, "
        "auto-scaled middle modules, and corner posts at sharp bends."
    ),
    "frustum_scatter": (
        "frustum_scatter: camera-frustum, slope-angle, and distance-LOD culled Poisson-disk scatter "
        "materialized as GPU Geometry Nodes instancing."
    ),
    "anim_polish_ops": (
        "anim_polish_ops: 1-click Euler Gimbal Unwrap Filter, 3D Motion Arc Trajectory Ribbons, "
        "Armature Pose Library Save/Apply with blending, and Precision Skin Weight Hammer/Prune/Lock."
    ),
}


def pro_dcc_spec_rules():
    return {}


def pro_dcc_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    if kind not in PRO_DCC_SCHEMAS:
        return []
    refs = []
    for k in ("target_object", "source_object", "surface_object", "instance_object", "camera_object"):
        v = p.get(k)
        if isinstance(v, str) and v.strip():
            refs.append(v)
    return refs
