# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schemas, rules & work bounds for ``mesh_heightfield`` and ``mesh_parametric`` (NO_NUMPY_OK)."""

from .action_schema_types import (
    ALIAS,
    ANGLES,
    MAX_EDGES,
    MAX_FACES,
    MAX_VERTICES,
    NULLABLE_POINTER,
    SCALE,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
    vector,
)
from .mesh_surface_math import MAX_SURFACE_GRID, build_heightfield, build_parametric

_SHADES = ("FLAT", "SMOOTH", "AUTO_SMOOTH")
_UV_MODES = ("PARAMETRIC", "BOX", "SMART", "NONE")
_CAP_V_MODES = ("NONE", "START", "END", "BOTH")
_EMIT_ATTRS = ("SLOPE", "HEIGHT")
_NUM_OR_EXPR = {"oneOf": [number(-100000.0, 100000.0), text(512)]}
_FLAT_HEIGHTS = array(number(-100000.0, 100000.0), 4, MAX_SURFACE_GRID)
_NESTED_HEIGHTS = array(array(number(-100000.0, 100000.0), 2, 256), 2, 256)

_COMMON_SURFACE_FIELDS = {
    "alias": ALIAS,
    "seed": integer(0, 2147483647, 0),
    "uv": enum(_UV_MODES, "PARAMETRIC"),
    "shade": enum(_SHADES, "SMOOTH"),
    "smooth_angle_deg": number(0.0, 180.0, 35.0),
    "material": nullable(text()),
    "base_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "collection": nullable(text()),
    "parent": NULLABLE_POINTER,
    "location": vector([0, 0, 0]),
    "rotation": ANGLES,
    "rotation_deg": nullable(vector(limit=3600.0)),
    "scale": SCALE,
}

MESH_HEIGHTFIELD_SCHEMA = obj({
    "name": text(default="Angelo Heightfield"),
    "size": array(number(1e-5, 100000.0), 2, 2, [10.0, 10.0]),
    "resolution": array(integer(2, 256), 2, 2, [32, 32]),
    "height": nullable(text(512)),
    "heights": nullable({"oneOf": [_FLAT_HEIGHTS, _NESTED_HEIGHTS]}),
    "clamp_min": nullable(number(-100000.0, 100000.0)),
    "clamp_max": nullable(number(-100000.0, 100000.0)),
    "skirt_z": nullable(number(-100000.0, 100000.0)),
    "emit_attributes": array(enum(_EMIT_ATTRS), 0, 2, []),
    **_COMMON_SURFACE_FIELDS,
})

MESH_PARAMETRIC_SCHEMA = obj({
    "name": text(default="Angelo Parametric"),
    "u_range": array(_NUM_OR_EXPR, 2, 2, [0.0, "=tau"]),
    "v_range": array(_NUM_OR_EXPR, 2, 2, [0.0, "=pi"]),
    "u_steps": integer(2, 256, 32),
    "v_steps": integer(2, 256, 24),
    "x": _NUM_OR_EXPR,
    "y": _NUM_OR_EXPR,
    "z": _NUM_OR_EXPR,
    "close_u": boolean(False),
    "close_v": boolean(False),
    "cap_v": enum(_CAP_V_MODES, "NONE"),
    **_COMMON_SURFACE_FIELDS,
}, ["x", "y", "z"])

MESH_SURFACE_SCHEMAS = {
    "mesh_heightfield": MESH_HEIGHTFIELD_SCHEMA,
    "mesh_parametric": MESH_PARAMETRIC_SCHEMA,
}
MESH_SURFACE_SCENE_KINDS = frozenset()
MESH_SURFACE_CREATE_KINDS = frozenset({"mesh_heightfield", "mesh_parametric"})
MESH_SURFACE_MUTATIONS = {
    "mesh_heightfield": ["object", "mesh"],
    "mesh_parametric": ["object", "mesh"],
}
MESH_SURFACE_CREATES = {
    "mesh_heightfield": ["object", "mesh"],
    "mesh_parametric": ["object", "mesh"],
}
MESH_SURFACE_GEOMETRY_KEEPS = frozenset({"mesh_heightfield", "mesh_parametric"})
MESH_SURFACE_NOTES = {
    "mesh_heightfield": (
        "mesh_heightfield: generates a terrain/relief grid from a safe '=expr' over (x,y,u,v,r,seed) or a flat/nested "
        "heights array, with clamp_min/clamp_max, optional watertight skirt_z base, and SLOPE/HEIGHT vertex attributes."
    ),
    "mesh_parametric": (
        "mesh_parametric: evaluates a parametric surface (x,y,z) from '=expr' formulas over (u,v,tu,tv,seed) across "
        "u_range/v_range (supporting '=tau'/'=pi'), with close_u/close_v seam stitching, pole welding, and cap_v."
    ),
}


def _check_scale(params, kind):
    scale = params.get("scale")
    if isinstance(scale, list) and any(abs(float(v)) < 1e-6 for v in scale):
        raise ValueError(f"{kind} scale components must be nonzero")


def canonical_mesh_heightfield(result, _raw):
    """Cross-field and expression validation for ``mesh_heightfield``."""
    params = result["parameters"]
    _check_scale(params, "mesh_heightfield")
    nx, ny = int(params["resolution"][0]), int(params["resolution"][1])
    if nx * ny > MAX_SURFACE_GRID:
        raise ValueError(f"mesh_heightfield resolution product {nx}*{ny} exceeds {MAX_SURFACE_GRID}")
    if params.get("height") is None and params.get("heights") is None:
        raise ValueError("mesh_heightfield requires either 'height' expression or 'heights' array")
    if params.get("height") is not None and params.get("heights") is not None:
        raise ValueError("mesh_heightfield cannot specify both 'height' and 'heights'")
    if params.get("clamp_min") is not None and params.get("clamp_max") is not None:
        if float(params["clamp_min"]) > float(params["clamp_max"]):
            raise ValueError("mesh_heightfield clamp_min cannot exceed clamp_max")
    # Probe a small resolution or full grid for fast syntax/bounds verification.
    probe = dict(params, resolution=[min(nx, 4), min(ny, 4)]) if params.get("heights") is None else params
    build_heightfield(probe)


def canonical_mesh_parametric(result, _raw):
    """Cross-field and expression validation for ``mesh_parametric``."""
    params = result["parameters"]
    _check_scale(params, "mesh_parametric")
    nu, nv = int(params["u_steps"]), int(params["v_steps"])
    if nu * nv > MAX_SURFACE_GRID:
        raise ValueError(f"mesh_parametric u_steps*v_steps ({nu}*{nv}) exceeds {MAX_SURFACE_GRID}")
    if params.get("close_u") and nu < 3:
        raise ValueError("mesh_parametric close_u=True requires u_steps >= 3")
    if params.get("close_v") and nv < 3:
        raise ValueError("mesh_parametric close_v=True requires v_steps >= 3")
    probe = dict(params, u_steps=min(nu, 4 if params.get("close_u") else 3), v_steps=min(nv, 4 if params.get("close_v") else 3))
    build_parametric(probe)


def mesh_surface_spec_rules():
    return {
        "mesh_heightfield": canonical_mesh_heightfield,
        "mesh_parametric": canonical_mesh_parametric,
    }


def mesh_surface_references(operation):
    if operation.get("kind") not in MESH_SURFACE_SCHEMAS:
        return []
    parent = (operation.get("parameters") or {}).get("parent")
    return [parent] if isinstance(parent, str) and parent.strip() else []


def mesh_surface_work_counts(kind, params, base_counts):
    if kind == "mesh_heightfield":
        nx, ny = int(params.get("resolution", [32, 32])[0]), int(params.get("resolution", [32, 32])[1])
        has_skirt = params.get("skirt_z") is not None
        perim = 2 * (nx + ny - 2) if has_skirt else 0
        v = min(MAX_VERTICES, nx * ny + perim + (1 if has_skirt else 0))
        f = min(MAX_FACES, (nx - 1) * (ny - 1) + 2 * perim)
        e = min(MAX_EDGES, 2 * nx * ny + 3 * perim)
        return v, e, f
    if kind == "mesh_parametric":
        nu, nv = int(params.get("u_steps", 32)), int(params.get("v_steps", 24))
        v = min(MAX_VERTICES, nu * nv + 2)
        f = min(MAX_FACES, nu * nv + 2 * nu)
        e = min(MAX_EDGES, 2 * nu * nv + 2 * nu)
        return v, e, f
    return None
