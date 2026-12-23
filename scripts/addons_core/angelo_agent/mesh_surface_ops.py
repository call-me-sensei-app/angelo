# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged Blender 5.3 kernels for ``mesh_heightfield`` and ``mesh_parametric``."""

import bpy

try:
    import numpy as _np
except ImportError:
    _np = None

from .action_context import _check_counts
from .mesh_from_data_ops import (
    build_mesh_fast,
    finalize_created_mesh,
)
from .mesh_surface_math import build_heightfield, build_parametric
from .refusal_codes import RefusalError


def _build_mesh_datablock(context, name, verts, faces, face_uvs, params, *, trusted_unique=False):
    _check_counts(len(verts), max(len(verts), len(faces) * 2), len(faces))
    mesh = context.track_id(bpy.data.meshes.new(name + " Mesh"))
    uv_name = build_mesh_fast(
        mesh, verts, faces,
        face_uvs=face_uvs,
        shade=params.get("shade", "SMOOTH"),
        smooth_angle_deg=params.get("smooth_angle_deg", 35.0),
        uv_mode=params.get("uv") or "PARAMETRIC",
        require_faces=True,
        error_label=name,
        trusted_unique=trusted_unique,
    )
    return mesh, uv_name


def _write_point_float_attributes(mesh, attrs):
    written = []
    for attr_name, values in (attrs or {}).items():
        if len(values) != len(mesh.vertices):
            continue
        attr = mesh.attributes.get(attr_name)
        if attr is None:
            attr = mesh.attributes.new(name=attr_name, type="FLOAT", domain="POINT")
        if _np is not None:
            attr.data.foreach_set("value", _np.asarray(values, dtype=_np.float32))
        else:
            for idx, val in enumerate(values):
                attr.data[idx].value = float(val)
        written.append(attr_name)
    if written:
        mesh.update()
    return written


def apply_mesh_heightfield(context, operation):
    """Execute staged ``mesh_heightfield`` with optional watertight skirt and vertex attributes."""
    params = operation["parameters"]
    try:
        verts, faces, face_uvs, attrs = build_heightfield(params)
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from err

    mesh, uv_name = _build_mesh_datablock(
        context, params["name"], verts, faces, face_uvs, params, trusted_unique=True
    )
    written_attrs = _write_point_float_attributes(mesh, attrs)
    return finalize_created_mesh(
        context,
        operation,
        mesh,
        params,
        default_uv=uv_name,
        extra_readback={
            "resolution": list(params["resolution"]),
            "has_skirt": params.get("skirt_z") is not None,
            "attributes": written_attrs,
        },
        auto_alias=False,
    )


def apply_mesh_parametric(context, operation):
    """Execute staged ``mesh_parametric`` with safe math AST evaluation and seam/cap support."""
    params = operation["parameters"]
    try:
        verts, faces, face_uvs = build_parametric(params)
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from err

    mesh, uv_name = _build_mesh_datablock(
        context, params["name"], verts, faces, face_uvs, params, trusted_unique=False
    )
    return finalize_created_mesh(
        context,
        operation,
        mesh,
        params,
        default_uv=uv_name,
        extra_readback={
            "u_steps": int(params["u_steps"]),
            "v_steps": int(params["v_steps"]),
            "close_u": bool(params.get("close_u")),
            "close_v": bool(params.get("close_v")),
        },
        auto_alias=False,
    )
