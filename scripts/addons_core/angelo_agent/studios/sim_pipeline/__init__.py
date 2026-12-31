# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Versioned Simulation Pipeline Graph IR & Native Blender 5.3 AngeloSimNodeTree."""

from .ir import (
    compare_results,
    compute_pipeline_digest,
    default_pipeline_ir,
    diff_pipeline_digests,
    patch_pipeline_ir,
    plan_simulation,
    read_results_store,
    read_scene_pipeline_ir,
    record_simulation_result,
    sync_ir_from_scene,
    validate_pipeline_ir,
    write_scene_pipeline_ir,
)
from .spec import (
    NODE_CATALOG,
    PIPELINE_PROP,
    PIPELINE_SCHEMA_VERSION,
    RESULTS_PROP,
    SIM_TREE_IDNAME,
    SOCKET_SPECS,
)

__all__ = [
    "NODE_CATALOG",
    "PIPELINE_PROP",
    "PIPELINE_SCHEMA_VERSION",
    "RESULTS_PROP",
    "SIM_TREE_IDNAME",
    "SOCKET_SPECS",
    "compare_results",
    "compute_pipeline_digest",
    "default_pipeline_ir",
    "diff_pipeline_digests",
    "patch_pipeline_ir",
    "plan_simulation",
    "read_results_store",
    "read_scene_pipeline_ir",
    "record_simulation_result",
    "sync_ir_from_scene",
    "validate_pipeline_ir",
    "write_scene_pipeline_ir",
]
