# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for VAT, VFX Flipbooks, Live Link v2 & Guided AI Mesh Cleanup (NO_NUMPY_OK)."""

from ...action_schema_types import (
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

VAT_OPS = ("VAT_BAKE", "FLIPBOOK_PACK", "LIVE_LINK_V2_EXPORT", "AI_MESH_CLEANUP")
VAT_MODES = ("SOFT_BODY", "RIGID_BODY", "FLUID_TOPOLOGY")
VAT_ENGINES = ("UNREAL", "UNITY", "GODOT", "THREEJS", "ALL")

VAT_LIVELINK_SCHEMA = obj({
    "operation": enum(VAT_OPS, "VAT_BAKE"),
    "target_object": nullable(text(64)),
    "vat_mode": enum(VAT_MODES, "SOFT_BODY"),
    "engine": enum(VAT_ENGINES, "ALL"),
    "frame_start": integer(1, 100000, 1),
    "frame_end": integer(2, 100000, 24),
    "output_dir": nullable(text(512)),
    "use_exr": boolean(True),
    "flipbook_cols": integer(2, 16, 4),
    "flipbook_rows": integer(2, 16, 4),
    "flipbook_tile_px": integer(32, 512, 128),
    "target_faces": integer(100, 100000, 2500),
    "merge_distance": number(1e-5, 0.1, 0.0005),
    "uv_margin": number(0.001, 0.1, 0.015),
    "run_retopo": boolean(True),
    "run_uv_pack": boolean(True),
}, required=("operation",))

VAT_LIVELINK_SCHEMAS = {"vat_livelink_ops": VAT_LIVELINK_SCHEMA}
VAT_LIVELINK_SCENE_KINDS = {"vat_livelink_ops"}
VAT_LIVELINK_MUTATIONS = {"vat_livelink_ops": ("scene", "object", "mesh", "images")}
VAT_LIVELINK_NOTES = {
    "vat_livelink_ops": (
        "vat_livelink_ops: bakes Soft-Body, Rigid-Body & Changing-Topology Fluid Vertex Animation Textures "
        "(EXR/PNG + MIT shaders for Unreal/Unity/Godot/Three.js), packs VFX Flipbook sprite sheets, exports "
        "Live Link v2 auto-configured engine descriptors, and runs the 1-click Guided AI Mesh Cleanup flow."
    ),
}
VAT_LIVELINK_GEOMETRY_KEEPS = set()
