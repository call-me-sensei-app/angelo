# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged Blender 5.3 kernel for ``mesh_profile`` (EXTRUDE / REVOLVE / SWEEP / LOFT)."""

import bmesh
import bpy

from .action_context import _check_counts
from .mesh_from_data_ops import (
    apply_box_uv_bm,
    apply_shading_bm,
    finalize_created_mesh,
)
from .mesh_profile_math import build_profile_mesh
from .refusal_codes import RefusalError


def apply_mesh_profile(context, operation):
    """Execute staged ``mesh_profile`` using pure-Python contour/boolean/triangulation builders."""
    params = operation["parameters"]
    try:
        verts, faces, face_uvs = build_profile_mesh(params)
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from err

    _check_counts(len(verts), max(len(verts), len(faces) * 2), len(faces))
    mesh = context.track_id(bpy.data.meshes.new(params["name"] + " Mesh"))
    bm = bmesh.new()
    uv_mode = str(params.get("uv") or "PARAMETRIC").upper()
    uv_name = None
    try:
        bm_verts = [bm.verts.new(co) for co in verts]
        uv_layer = bm.loops.layers.uv.new("UVMap") if uv_mode == "PARAMETRIC" else None
        if uv_layer is not None:
            uv_name = "UVMap"
        for f, fuv in zip(faces, face_uvs):
            fverts = tuple(bm_verts[idx] for idx in f)
            if len(set(fverts)) < 3:
                continue
            try:
                bm_face = bm.faces.new(fverts)
            except ValueError:
                continue
            if uv_layer is not None and fuv is not None:
                for loop, uv in zip(bm_face.loops, fuv):
                    loop[uv_layer].uv = uv

        if not bm.faces:
            raise RefusalError("mesh_profile produced no valid faces", code="VALIDATION")
        bm.normal_update()
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.normal_update()
        apply_shading_bm(bm, params.get("shade", "AUTO_SMOOTH"), params.get("smooth_angle_deg", 35.0))
        if uv_mode == "BOX":
            uv_name = apply_box_uv_bm(bm, uv_name="UVMap")
        _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()

    return finalize_created_mesh(
        context,
        operation,
        mesh,
        params,
        default_uv=uv_name,
        extra_readback={"op": params["op"], "plane": params["plane"]},
        auto_alias=False,
    )
