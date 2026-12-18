# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema and pure math for Volume Builder SDF, Parametric Array, Metric UV & 2.5D Snap (no bpy, no numpy)."""

import math
import random

from .action_schema_types import NULLABLE_POINTER, boolean, enum, integer, nullable, number, obj, text, vector

SDF_OPERATIONS = ("UNION", "DIFFERENCE", "INTERSECT")
ARRAY_MODES = ("GRID", "RADIAL", "SPLINE", "PHYLLOTAXIS")
SNAP_PLANES = ("XY", "XZ", "YZ")

_GOLDEN_ANGLE_RAD = math.pi * (3.0 - math.sqrt(5.0))


def _resample_polyline(points, count):
    """Arc-length resample a 3D polyline into ``count`` evenly spaced ``(pos, tangent)`` pairs."""
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in points]
    if len(pts) < 2 or count <= 1:
        p0 = pts[0] if pts else (0.0, 0.0, 0.0)
        return [(p0, (1.0, 0.0, 0.0))]

    cum = [0.0]
    for i in range(1, len(pts)):
        d = math.dist(pts[i - 1], pts[i])
        cum.append(cum[-1] + d)
    total = cum[-1]
    if total < 1e-8:
        return [(pts[0], (1.0, 0.0, 0.0)) for _ in range(count)]

    out = []
    seg = 0
    for k in range(count):
        s = total * (k / max(1, count - 1))
        while seg + 1 < len(cum) - 1 and cum[seg + 1] < s:
            seg += 1
        seg_len = max(1e-8, cum[seg + 1] - cum[seg])
        t = max(0.0, min(1.0, (s - cum[seg]) / seg_len))
        p0, p1 = pts[seg], pts[seg + 1]
        pos = (
            p0[0] + (p1[0] - p0[0]) * t,
            p0[1] + (p1[1] - p0[1]) * t,
            p0[2] + (p1[2] - p0[2]) * t,
        )
        dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        nrm = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
        out.append((pos, (dx / nrm, dy / nrm, dz / nrm)))
    return out


def generate_array_transforms(
    mode="GRID",
    count=8,
    count_y=1,
    count_z=1,
    spacing=(1.0, 1.0, 1.0),
    radius=1.0,
    align_to_tangent=True,
    jitter_scale=0.0,
    jitter_rot_deg=0.0,
    seed=42,
    spline_points=None,
):
    """Generate deterministic ``[(loc_xyz, rot_euler_xyz, scale_xyz), ...]`` for Parametric Array."""
    rng = random.Random(int(seed))
    sx, sy, sz = float(spacing[0]), float(spacing[1]), float(spacing[2])
    j_scale = max(0.0, min(0.8, float(jitter_scale)))
    j_rot = math.radians(max(0.0, min(180.0, float(jitter_rot_deg))))

    raw = []
    if mode == "GRID":
        nx, ny, nz = max(1, int(count)), max(1, int(count_y)), max(1, int(count_z))
        for iz in range(nz):
            for iy in range(ny):
                for ix in range(nx):
                    raw.append(((ix * sx, iy * sy, iz * sz), (0.0, 0.0, 0.0)))
    elif mode == "RADIAL":
        n = max(1, int(count))
        r = float(radius)
        for i in range(n):
            theta = (2.0 * math.pi * i) / n
            pos = (r * math.cos(theta), r * math.sin(theta), 0.0)
            rot = (0.0, 0.0, theta) if align_to_tangent else (0.0, 0.0, 0.0)
            raw.append((pos, rot))
    elif mode == "PHYLLOTAXIS":
        n = max(1, int(count))
        r_max = float(radius)
        for i in range(n):
            theta = i * _GOLDEN_ANGLE_RAD
            r = r_max * math.sqrt(i / max(1, n - 1)) if n > 1 else 0.0
            pos = (r * math.cos(theta), r * math.sin(theta), 0.0)
            rot = (0.0, 0.0, theta) if align_to_tangent else (0.0, 0.0, 0.0)
            raw.append((pos, rot))
    elif mode == "SPLINE":
        n = max(1, int(count))
        pts = spline_points
        if not pts or len(pts) < 2:
            pts = [(sx * (k / 16.0) * max(1, n - 1), math.sin(k * 0.4) * float(radius) * 0.5, 0.0) for k in range(17)]
        for pos, tan in _resample_polyline(pts, n):
            if align_to_tangent:
                yaw = math.atan2(tan[1], tan[0])
                pitch = -math.asin(max(-1.0, min(1.0, tan[2])))
                rot = (0.0, pitch, yaw)
            else:
                rot = (0.0, 0.0, 0.0)
            raw.append((pos, rot))
    else:
        raise ValueError(f"Unsupported parametric array mode: {mode!r}")

    transforms = []
    for pos, (rx, ry, rz) in raw:
        if j_scale > 0.0:
            s_val = max(0.1, 1.0 + rng.uniform(-j_scale, j_scale))
            scl = (s_val, s_val, s_val)
        else:
            scl = (1.0, 1.0, 1.0)
        if j_rot > 0.0:
            rot = (
                rx + rng.uniform(-j_rot, j_rot),
                ry + rng.uniform(-j_rot, j_rot),
                rz + rng.uniform(-j_rot, j_rot),
            )
        else:
            rot = (rx, ry, rz)
        transforms.append((pos, rot, scl))
    return transforms


def compute_metric_uv_scale_factor(tri_areas_3d, tri_areas_uv, tile_size_m=1.0):
    """Exact uniform UV scale factor so 1.0 UV unit corresponds to ``tile_size_m`` real-world meters."""
    a3 = sum(max(0.0, float(a)) for a in tri_areas_3d)
    auv = sum(max(0.0, float(a)) for a in tri_areas_uv)
    tile = max(1e-5, float(tile_size_m))
    if a3 <= 1e-12 or auv <= 1e-12:
        return 1.0
    return math.sqrt(a3 / auv) / tile


def snap_25d_project(source_xyz, hit_xyz, lock_plane="XY"):
    """Project ``hit_xyz`` onto the 2 free axes while preserving the locked axis of ``source_xyz``."""
    sx, sy, sz = float(source_xyz[0]), float(source_xyz[1]), float(source_xyz[2])
    hx, hy, hz = float(hit_xyz[0]), float(hit_xyz[1]), float(hit_xyz[2])
    if lock_plane == "XY":
        return (hx, hy, sz)
    if lock_plane == "XZ":
        return (hx, sy, hz)
    if lock_plane == "YZ":
        return (sx, hy, hz)
    raise ValueError(f"Unsupported 2.5D snap plane: {lock_plane!r}")


VOLUME_SDF_BUILD_SCHEMA = obj({
    "operation": enum(SDF_OPERATIONS, "UNION"),
    "operand": NULLABLE_POINTER,
    "voxel_size": number(0.00005, 0.5, 0.025),
    "smooth_iters": integer(0, 16, 2),
    "dilate_mm": number(-50.0, 50.0, 0.0),
    "use_geometry_nodes": boolean(True),
    "bake_mesh": boolean(True),
}, [])

PARAMETRIC_ARRAY_BUILD_SCHEMA = obj({
    "mode": enum(ARRAY_MODES, "GRID"),
    "count": integer(1, 256, 6),
    "count_y": integer(1, 32, 1),
    "count_z": integer(1, 32, 1),
    "spacing": vector([1.0, 1.0, 1.0]),
    "radius": number(0.0005, 100.0, 1.5),
    "align_to_tangent": boolean(True),
    "jitter_scale": number(0.0, 0.8, 0.0),
    "jitter_rot_deg": number(0.0, 180.0, 0.0),
    "seed": integer(0, 999999, 42),
    "source": NULLABLE_POINTER,
    "non_destructive": boolean(False),
}, ["mode"])

UV_REAL_WORLD_SCALE_SCHEMA = obj({
    "tile_size_m": number(0.01, 100.0, 1.0),
    "uv_map": nullable(text(63)),
    "per_island": boolean(True),
}, [])

VOLUME_ARRAY_SCHEMAS = {
    "volume_sdf_build": VOLUME_SDF_BUILD_SCHEMA,
    "parametric_array_build": PARAMETRIC_ARRAY_BUILD_SCHEMA,
    "uv_real_world_scale": UV_REAL_WORLD_SCALE_SCHEMA,
}
VOLUME_ARRAY_MUTATIONS = {
    "volume_sdf_build": ("object", "mesh", "modifiers"),
    "parametric_array_build": ("object", "mesh", "modifiers"),
    "uv_real_world_scale": ("object", "mesh"),
}
VOLUME_ARRAY_CREATES = {
    "volume_sdf_build": ["node_group_if_geonodes"],
    "parametric_array_build": ["node_group_if_geonodes"],
}
VOLUME_ARRAY_NOTES = {
    "volume_sdf_build": (
        "volume_sdf_build: Geometry-Nodes-backed Volume Builder SDF CSG (UNION/DIFFERENCE/INTERSECT with optional "
        "operand mesh), smooth iterations, and normal-offset Dilate/Erode in mm. Uses native OpenVDB Mesh-to-Volume / "
        "Volume-to-Mesh when compiled in and falls back seamlessly to exact Manifold Boolean + Taubin SDF smoothing."
    ),
    "parametric_array_build": (
        "parametric_array_build: bakes a deterministic parametric instance array (GRID, RADIAL, SPLINE along optional "
        "source curve, or PHYLLOTAXIS golden-angle spiral) with tangent alignment and seeded scale/rotation jitter."
    ),
    "uv_real_world_scale": (
        "uv_real_world_scale: rescales UV islands on a mesh to exact 1:1 Real-World Map Size so 1.0 UV unit equals "
        "tile_size_m meters."
    ),
}


def canonical_parametric_array(result, _raw):
    params = result["parameters"]
    if params["mode"] == "GRID":
        total = params["count"] * params["count_y"] * params["count_z"]
        if total > 512:
            raise ValueError("parametric_array_build GRID total instances must be <= 512")


def volume_array_spec_rules():
    return {"parametric_array_build": canonical_parametric_array}


def volume_array_references(operation):
    kind = operation.get("kind")
    params = operation.get("parameters") or {}
    if kind == "volume_sdf_build" and params.get("operand"):
        return [params["operand"]]
    if kind == "parametric_array_build" and params.get("source"):
        return [params["source"]]
    return []


def volume_array_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind == "parametric_array_build":
        n = params["count"] * (params["count_y"] * params["count_z"] if params["mode"] == "GRID" else 1)
        return v * n, e * n, f * n
    return v, e, f
