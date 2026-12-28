# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``lidar_scan_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

LIDAR_SCAN_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "IMPORT",
    "DOWNSAMPLE",
    "CLEAN",
    "EXTRACT_PLANES",
    "TO_BIM",
    "COMMIT",
)
CLEAN_METHODS = ("SOR", "CROP")
RECEIPT_MODES = ("SUMMARY", "FULL")

LIDAR_SCAN_SCHEMA = obj(
    {
        "operation": enum(LIDAR_SCAN_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "filepath": nullable(text(512)),
        "cloud_name": text(64, "Angelo_LiDAR_Scan"),
        "max_points": integer(100, 10000000, 500000),
        "voxel_size_m": number(0.005, 5.0, 0.05),
        "method": enum(CLEAN_METHODS, "SOR"),
        "min_neighbors": integer(1, 64, 4),
        "z_sigma": number(0.5, 6.0, 2.0),
        "crop_min": nullable(array(number(-1e6, 1e6), 3, 3)),
        "crop_max": nullable(array(number(-1e6, 1e6), 3, 3)),
        "max_planes": integer(1, 32, 8),
        "dist_thresh_m": number(0.005, 0.5, 0.035),
        "min_area_m2": number(0.05, 1000.0, 0.25),
        "wall_thickness_m": number(0.05, 1.0, 0.2),
        "epsg": nullable(text(32)),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

LIDAR_SCAN_SCHEMAS = {"lidar_scan_ops": LIDAR_SCAN_SCHEMA}
LIDAR_SCAN_SCENE_KINDS = {"lidar_scan_ops"}
LIDAR_SCAN_MUTATIONS = {
    "lidar_scan_ops": ("scene", "object", "mesh"),
}
LIDAR_SCAN_GEOMETRY_KEEPS = frozenset()
LIDAR_SCAN_NOTES = {
    "lidar_scan_ops": (
        "Use for native LiDAR point cloud inspection & import (.LAS 1.2-1.4, .XYZ, .PTS; optional laspy .LAZ; .E57 XML/header inspect) with float64 "
        "scene-shared georeference origin rebasing (zero UTM float32 jitter), voxel LOD downsampling, "
        "non-destructive SOR/crop masking + COMMIT, orientation-constrained RANSAC floor/wall/ceiling extraction "
        "with 2D component splitting, and 1-click Scan-to-BIM solid wall/slab generation · "
        "Not for Gaussian Splat radiance fields -> gsplat_studio_ops."
    ),
}

__all__ = (
    "CLEAN_METHODS",
    "LIDAR_SCAN_GEOMETRY_KEEPS",
    "LIDAR_SCAN_MUTATIONS",
    "LIDAR_SCAN_NOTES",
    "LIDAR_SCAN_OPS",
    "LIDAR_SCAN_SCENE_KINDS",
    "LIDAR_SCAN_SCHEMA",
    "LIDAR_SCAN_SCHEMAS",
)
