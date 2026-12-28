# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compatibility facade re-exporting pure-Python rig, skinning, deformer & AGCD math solvers (NO_NUMPY_OK)."""

from .agcd_codec import (
    AGCD_HEADER_FMT,
    AGCD_HEADER_SIZE,
    AGCD_MAGIC,
    AGCD_VERSION,
    AGCT_HEADER_FMT,
    AGCT_HEADER_SIZE,
    AGCT_MAGIC,
    AGCT_VERSION,
    CODE_TO_ENGINE,
    ENGINE_CODES,
    convert_coords_for_engine,
    decode_cage_frame,
    encode_cage_frame,
    encode_cage_topology,
    topology_crc32,
    topology_crc32_arrays,
)
from .rig_math import (
    default_modules_for_preset,
    expand_rig_modules,
    resolve_blueprint_with_layers,
    validate_safe_driver_expr,
)
from .skin_deform_math import (
    apply_procedural_brush_strokes,
    build_shot_envelope_keys,
    composite_skin_layers,
    compute_matrix_curve_weights,
    mirror_bone_name,
    solve_rbf_spatial,
    solve_voronoi_spatial,
)

__all__ = [
    "AGCD_HEADER_FMT", "AGCD_HEADER_SIZE", "AGCD_MAGIC", "AGCD_VERSION",
    "AGCT_HEADER_FMT", "AGCT_HEADER_SIZE", "AGCT_MAGIC", "AGCT_VERSION",
    "CODE_TO_ENGINE", "ENGINE_CODES", "convert_coords_for_engine",
    "decode_cage_frame", "encode_cage_frame", "encode_cage_topology",
    "topology_crc32", "topology_crc32_arrays",
    "default_modules_for_preset", "expand_rig_modules",
    "resolve_blueprint_with_layers", "validate_safe_driver_expr",
    "apply_procedural_brush_strokes", "build_shot_envelope_keys",
    "composite_skin_layers", "compute_matrix_curve_weights",
    "mirror_bone_name", "solve_rbf_spatial", "solve_voronoi_spatial",
]
