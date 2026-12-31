# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 extraction (with Stage-1 7-pt UV lookahead) and Mesh-to-Hair v2 post-materializer."""

import bmesh
import bpy
import numpy as np

from .groom_abc_export import export_groom_abc, write_ue5_curves_attributes
from .mesh_to_hair_despill_math import sample_triangles_uv_lookahead
from .mesh_to_hair_materials import _material_image_and_base_color
from .refusal_codes import RefusalError


def extract_world_triangles_and_colors(obj, sample_colors=True, *,
                                       use_uv_lookahead=True,
                                       key_rgb=(0.22, 0.92, 0.22),
                                       return_lookahead=False):
    """Extract triangulated world-space ``(verts, tris, tri_rgb, colors_are_srgb)`` from a MESH.

    Raw triangle samples are ALWAYS returned in ``tri_rgb`` so chroma-key splitting never misclassifies
    mannequin triangles via UV lookahead. When ``return_lookahead=True`` and ``use_uv_lookahead=True``,
    returns a 5-tuple ``(..., lookahead_lin_rgb)`` for clean hair-albedo recovery AFTER keying.
    """
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise RefusalError("mesh_to_hair_groom: expected a MESH object", code="VALIDATION")
    mw = obj.matrix_world
    if abs(mw.determinant()) < 1e-12:
        raise RefusalError(f"mesh_to_hair_groom: object {obj.name!r} has singular (zero-scale) transform", code="VALIDATION")

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    if len(bm.verts) == 0 or len(bm.faces) == 0:
        bm.free()
        raise RefusalError(f"mesh_to_hair_groom: mesh {obj.name!r} has no faces", code="VALIDATION")
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    nv, nt = len(bm.verts), len(bm.faces)
    local_v = np.empty((nv, 3), dtype=np.float64)
    for i, v in enumerate(bm.verts):
        local_v[i] = (v.co.x, v.co.y, v.co.z)
    m_arr = np.array(mw, dtype=np.float64)
    verts = local_v @ m_arr[:3, :3].T + m_arr[:3, 3][None, :]

    tris = np.empty((nt, 3), dtype=np.int32)
    mat_idx = np.empty(nt, dtype=np.int32)
    for fi, f in enumerate(bm.faces):
        tris[fi] = (f.verts[0].index, f.verts[1].index, f.verts[2].index)
        mat_idx[fi] = int(f.material_index)

    tri_rgb = None
    lookahead_lin = None
    colors_are_srgb = False
    if sample_colors:
        uv_layer = bm.loops.layers.uv.active
        col_loop = bm.loops.layers.float_color.active or bm.loops.layers.color.active
        col_vert = bm.verts.layers.float_color.active or bm.verts.layers.color.active

        mats = list(obj.data.materials)
        mat_cache = {}
        has_any_tex = False
        has_any_mat = len(mats) > 0
        tex_is_srgb = False
        for mi, mat in enumerate(mats):
            img, base_rgb = _material_image_and_base_color(mat)
            px_arr = None
            if img is not None and img.size[0] > 0 and img.size[1] > 0:
                w, h = int(img.size[0]), int(img.size[1])
                raw = np.empty(w * h * 4, dtype=np.float32)
                try:
                    img.pixels.foreach_get(raw)
                    px_arr = raw.reshape(h, w, 4)[:, :, :3]
                    has_any_tex = True
                    cs = getattr(getattr(img, "colorspace_settings", None), "name", "sRGB")
                    if str(cs).lower() in {"srgb", "display p3"}:
                        tex_is_srgb = True
                except Exception:
                    px_arr = None
            mat_cache[mi] = (px_arr, np.asarray(base_rgb, dtype=np.float64))

        if has_any_tex and uv_layer is not None:
            tri_rgb = np.empty((nt, 3), dtype=np.float64)
            lookahead_lin = np.empty((nt, 3), dtype=np.float64) if use_uv_lookahead else None
            tri_uvs = np.empty((nt, 3, 2), dtype=np.float64)
            for fi, f in enumerate(bm.faces):
                for li in range(3):
                    uv = f.loops[li][uv_layer].uv
                    tri_uvs[fi, li] = (uv.x, uv.y)
            colors_are_srgb = tex_is_srgb
            for mi in np.unique(mat_idx).tolist():
                mask = mat_idx == mi
                px_arr, base_c = mat_cache.get(int(mi), (None, np.array([0.5, 0.5, 0.5])))
                if px_arr is not None:
                    h, w, _ = px_arr.shape
                    c_uv = tri_uvs[mask].mean(axis=1)
                    ix = np.clip(np.round((c_uv[:, 0] % 1.0) * (w - 1)).astype(np.int32), 0, w - 1)
                    iy = np.clip(np.round((c_uv[:, 1] % 1.0) * (h - 1)).astype(np.int32), 0, h - 1)
                    tri_rgb[mask] = px_arr[iy, ix]
                    if use_uv_lookahead:
                        lin_rgb, _sp = sample_triangles_uv_lookahead(
                            px_arr, tri_uvs[mask], key_rgb=key_rgb, is_srgb=tex_is_srgb,
                        )
                        lookahead_lin[mask] = lin_rgb
                else:
                    tri_rgb[mask] = base_c
                    if lookahead_lin is not None:
                        lookahead_lin[mask] = base_c
        elif col_loop is not None:
            tri_rgb = np.empty((nt, 3), dtype=np.float64)
            for fi, f in enumerate(bm.faces):
                c0, c1, c2 = f.loops[0][col_loop], f.loops[1][col_loop], f.loops[2][col_loop]
                tri_rgb[fi] = ((c0[0] + c1[0] + c2[0]) / 3.0,
                               (c0[1] + c1[1] + c2[1]) / 3.0,
                               (c0[2] + c1[2] + c2[2]) / 3.0)
        elif col_vert is not None:
            tri_rgb = np.empty((nt, 3), dtype=np.float64)
            for fi, f in enumerate(bm.faces):
                c0, c1, c2 = f.verts[0][col_vert], f.verts[1][col_vert], f.verts[2][col_vert]
                tri_rgb[fi] = ((c0[0] + c1[0] + c2[0]) / 3.0,
                               (c0[1] + c1[1] + c2[1]) / 3.0,
                               (c0[2] + c1[2] + c2[2]) / 3.0)
        elif has_any_mat:
            tri_rgb = np.empty((nt, 3), dtype=np.float64)
            for fi in range(nt):
                _px, base_c = mat_cache.get(int(mat_idx[fi]), (None, np.array([0.5, 0.5, 0.5])))
                tri_rgb[fi] = base_c

    bm.free()
    if return_lookahead:
        return verts, tris, tri_rgb, colors_are_srgb, lookahead_lin
    return verts, tris, tri_rgb, colors_are_srgb


def apply_v2_materialization(scene, primary_obj, payload, extra_objs, *, allow_file_export=True, on_alloc=None):
    """Apply UE5 Groom v1.5 curve attributes, optional watertight dermis mesh, and optional .abc export."""
    name = payload["name"]
    if primary_obj.type == "CURVES" and payload.get("write_ue5_attributes", True):
        n_s = len(primary_obj.data.curves)
        n_p = len(primary_obj.data.points)
        rad_attr = primary_obj.data.attributes.get("radius")
        radii_pt = None
        if rad_attr is not None and len(rad_attr.data) == n_p:
            radii_pt = np.empty(n_p, dtype=np.float32)
            rad_attr.data.foreach_get("value", radii_pt)
            # Scale per-strand radii if facial regions have custom strand_radii.
            s_rads = payload.get("strand_radii")
            if s_rads and len(s_rads) == n_s:
                pts_per = max(1, n_p // max(n_s, 1))
                t_prof = np.linspace(0.0, 1.0, pts_per, dtype=np.float32)
                taper = np.maximum(1.0 - 0.86 * (t_prof ** 1.25), 0.12)
                s_arr = np.asarray(s_rads, dtype=np.float32)
                radii_pt = (s_arr[:, None] * taper[None, :]).ravel()
                rad_attr.data.foreach_set("value", radii_pt)

        write_ue5_curves_attributes(
            primary_obj.data,
            region_ids=payload.get("hair_region_ids"),
            guide_flags=payload.get("groom_guide"),
            root_uvs=payload.get("groom_root_uv"),
            radii=radii_pt,
            strand_colors=payload.get("strand_colors"),
        )
        primary_obj["angelo_mesh_to_hair_v2"] = True

    if payload.get("reconstruct_dermis") and payload.get("reconstructed_scalp_tris"):
        rv = np.asarray(payload["reconstructed_scalp_verts"], dtype=np.float64)
        rt = np.asarray(payload["reconstructed_scalp_tris"], dtype=np.int32)
        if len(rt) > 0:
            me = bpy.data.meshes.new(f"{name}_WatertightDermis_Mesh")
            me.from_pydata(rv.tolist(), [], rt.tolist())
            me.update()
            d_obj = bpy.data.objects.new(f"{name}_WatertightDermis", me)
            if on_alloc is not None:
                on_alloc("object", d_obj)
            scene.collection.objects.link(d_obj)
            d_obj["angelo_watertight_dermis_v1"] = True
            extra_objs.append(d_obj)

    abc_summary = None
    abc_path = payload.get("export_abc_path")
    if allow_file_export and abc_path and primary_obj.type == "CURVES":
        abc_summary = export_groom_abc(
            primary_obj,
            abc_path,
            coord_preset=payload.get("export_abc_preset", "ALEMBIC_YUP_CM"),
            ue5_scale=float(payload.get("ue5_scale", 1.0)),
            ue5_offset_cm=tuple(payload.get("ue5_offset_cm", (0.0, 0.0, 0.0))),
            export_groups=payload.get("export_groups"),
            cubic_bezier=bool(payload.get("export_abc_cubic", False)),
            verify=True,
        )
    return abc_summary
