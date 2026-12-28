# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``gsplat_studio_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

GSPLAT_STUDIO_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "CLEAN",
    "CROP_LASSO",
    "CALIBRATE_COLOR",
    "BUILD_SHADOW_CATCHER",
    "COMMIT",
)
COLOR_MODES = ("CAPTURE_FAITHFUL", "CG_UNDER_AGX")
RECEIPT_MODES = ("SUMMARY", "FULL")

GSPLAT_STUDIO_SCHEMA = obj(
    {
        "operation": enum(GSPLAT_STUDIO_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "voxel_size_m": number(0.005, 5.0, 0.12),
        "min_neighbors": integer(1, 64, 4),
        "min_opacity": number(0.0, 1.0, 0.05),
        "max_scale_ratio": number(2.0, 1000.0, 40.0),
        "lasso_polygon": array(array(number(-0.5, 1.5), 2, 2), 0, 128, []),
        "invert_lasso": boolean(False),
        "camera_name": nullable(text(64)),
        "color_mode": enum(COLOR_MODES, "CAPTURE_FAITHFUL"),
        "plane_dist_thresh_m": number(0.005, 0.5, 0.04),
        "catcher_name": text(64, "Angelo_3DGS_ShadowCatcher"),
        "glossy_reflection": number(0.0, 1.0, 0.15),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

GSPLAT_STUDIO_SCHEMAS = {"gsplat_studio_ops": GSPLAT_STUDIO_SCHEMA}
GSPLAT_STUDIO_SCENE_KINDS = {"gsplat_studio_ops"}
GSPLAT_STUDIO_MUTATIONS = {
    "gsplat_studio_ops": ("scene", "object", "mesh", "materials"),
}
GSPLAT_STUDIO_GEOMETRY_KEEPS = frozenset()
GSPLAT_STUDIO_NOTES = {
    "gsplat_studio_ops": (
        "Use for 3D Gaussian Splatting (3DGS) production cleanup: zero-SciPy 27-neighbor voxel SOR floater "
        "removal + opacity/scale-anisotropy filtering (non-destructive mask until COMMIT), 2D camera-space lasso "
        "polygon crop, exact SH0 sRGB-EOTF AgX color calibration, and 1-click RANSAC Shadow-Catcher & Reflection "
        "proxy mesh extraction · Not for LiDAR .LAS/.E57 point clouds -> lidar_scan_ops."
    ),
}

__all__ = (
    "COLOR_MODES",
    "GSPLAT_STUDIO_GEOMETRY_KEEPS",
    "GSPLAT_STUDIO_MUTATIONS",
    "GSPLAT_STUDIO_NOTES",
    "GSPLAT_STUDIO_OPS",
    "GSPLAT_STUDIO_SCENE_KINDS",
    "GSPLAT_STUDIO_SCHEMA",
    "GSPLAT_STUDIO_SCHEMAS",
)
