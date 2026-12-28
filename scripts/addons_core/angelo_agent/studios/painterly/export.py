# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Game-engine & illustration export for Painterly Studio (``REALIZED_CARDS`` GLB + ``UV_TEXTURE``).

Because the 16-tile ``Angelo_Painterly_BrushAtlas`` already carries a pre-thresholded crisp mask in
its Alpha channel and UV0 maps every stroke to its tile, ``REALIZED_CARDS`` exports directly to
glTF 2.0 (``.glb``) in under a second with zero Cycles baking:
- ``TEXCOORD_0`` = Atlas tile UV (``UVMap``)
- ``TEXCOORD_1`` = ``(pressure, seed)``
- ``COLOR_0`` = sRGB vertex pigment + pressure alpha (modulates glTF ``alphaCutoff = 0.5``)
- ``NORMAL`` = Faceted custom normals (preserving noon->sunset relighting inside Unreal/Unity/Godot/Three.js!)
- ``alphaMode = MASK``
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

from ...v300_path_guard import require_write_path
from .brush_atlas import ensure_blender_brush_atlas, generate_brush_atlas_rgba
from .math_layout import linear_to_srgb
from .spec import canonical_export_path


def export_realized_cards_glb(
    context,
    shell_obj,
    output_path: str,
    *,
    seed: int = 42,
    overwrite: bool = False,
) -> dict:
    """Realize the evaluated painterly stroke shell into a game-ready glTF 2.0 ``.glb``."""
    if bpy is None:
        raise RuntimeError("export_realized_cards_glb requires Blender (bpy)")

    # P1-31: Canonicalize suffix FIRST, then guard the exact final write path against traversal/symlinks
    norm_path = canonical_export_path(output_path, "REALIZED_CARDS")
    require_write_path(norm_path, forbid_symlinks=True)
    out = Path(norm_path)
    if out.exists() and not overwrite:
        raise FileExistsError(f"Output file already exists (set overwrite=True): {out}")
    out.parent.mkdir(parents=True, exist_ok=True)

    depsgraph = context.evaluated_depsgraph_get()
    eval_obj = shell_obj.evaluated_get(depsgraph)
    tmp_mesh = bpy.data.meshes.new_from_object(eval_obj, preserve_all_data_layers=True, depsgraph=depsgraph)
    tmp_mesh.name = f"{shell_obj.name}_GLB_Export"
    tmp_obj = None
    tmp_mat = None
    try:
        n_loops = len(tmp_mesh.loops)
        n_polys = len(tmp_mesh.polygons)
        if n_loops == 0 or n_polys == 0:
            raise ValueError("EMPTY_TARGET: evaluated painterly shell has zero geometry to export")

        # 1. Build COLOR_0 (BYTE_COLOR on CORNER) from face stroke_color + point stroke_pressure
        col_attr = tmp_mesh.color_attributes.new(name="Color", type="BYTE_COLOR", domain="CORNER")
        sc_attr = tmp_mesh.attributes.get("stroke_color")
        sp_attr = tmp_mesh.attributes.get("stroke_pressure")
        f_cols = np.ones((n_polys, 4), dtype=np.float32)
        if sc_attr is not None and len(sc_attr.data) == n_polys:
            buf = np.empty(n_polys * 4, dtype=np.float32)
            sc_attr.data.foreach_get("color", buf)
            f_cols = buf.reshape((n_polys, 4))

        p_press = np.ones(len(tmp_mesh.vertices), dtype=np.float32)
        if sp_attr is not None and len(sp_attr.data) == len(tmp_mesh.vertices):
            sp_attr.data.foreach_get("value", p_press)

        loop_verts = np.empty(n_loops, dtype=np.int32)
        tmp_mesh.loops.foreach_get("vertex_index", loop_verts)
        loop_totals = np.empty(n_polys, dtype=np.int32)
        tmp_mesh.polygons.foreach_get("loop_total", loop_totals)
        poly_ids = np.repeat(np.arange(n_polys, dtype=np.int32), loop_totals)

        corner_rgba = f_cols[poly_ids].copy()
        # Encode pressure-scaled alpha in [0.55, 1.0] so glTF alphaCutoff=0.5 respects stroke pressure
        corner_rgba[:, 3] = np.clip(0.55 + 0.45 * p_press[loop_verts], 0.52, 1.0)
        col_attr.data.foreach_set("color", corner_rgba.ravel())
        tmp_mesh.color_attributes.active_color = col_attr
        tmp_mesh.color_attributes.render_color_index = 0

        # 2. P1-29: Strip stroke_uv so TEXCOORD_0 = UVMap (atlas) and TEXCOORD_1 = UVMap_Params (pressure, seed)!
        if "stroke_uv" in tmp_mesh.uv_layers:
            tmp_mesh.uv_layers.remove(tmp_mesh.uv_layers["stroke_uv"])
        seed_attr = tmp_mesh.attributes.get("stroke_seed")
        f_seeds = np.zeros(n_polys, dtype=np.float32)
        if seed_attr is not None and len(seed_attr.data) == n_polys:
            seed_attr.data.foreach_get("value", f_seeds)
        uv1 = tmp_mesh.uv_layers.get("UVMap_Params") or tmp_mesh.uv_layers.new(name="UVMap_Params")
        uv1_arr = np.stack((p_press[loop_verts], f_seeds[poly_ids]), axis=1).astype(np.float32)
        uv1.data.foreach_set("uv", uv1_arr.ravel())
        if "UVMap" in tmp_mesh.uv_layers:
            tmp_mesh.uv_layers.active = tmp_mesh.uv_layers["UVMap"]
            tmp_mesh.uv_layers["UVMap"].active_render = True

        # 3. Assign clean glTF-native Principled BSDF (P1-28: ROUND node so Blender 5.3 glTF emits alphaMode=MASK!)
        atlas_img = ensure_blender_brush_atlas(seed=seed)
        tmp_mat = bpy.data.materials.new(f"{shell_obj.name}_GLTF_Mat")
        tmp_mat.use_nodes = True
        if hasattr(tmp_mat, "blend_method"):
            try:
                tmp_mat.blend_method = "CLIP"
            except Exception:
                pass
        if hasattr(tmp_mat, "alpha_threshold"):
            tmp_mat.alpha_threshold = 0.5
        if hasattr(tmp_mat, "use_backface_culling"):
            tmp_mat.use_backface_culling = False

        nt = tmp_mat.node_tree
        nt.nodes.clear()
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Roughness"].default_value = 0.85
        bsdf.inputs["Specular IOR Level"].default_value = 0.12
        out_m = nt.nodes.new("ShaderNodeOutputMaterial")
        vc_n = nt.nodes.new("ShaderNodeVertexColor")
        vc_n.layer_name = "Color"
        tex_n = nt.nodes.new("ShaderNodeTexImage")
        tex_n.image = atlas_img
        mul_a = nt.nodes.new("ShaderNodeMath")
        mul_a.operation = "MULTIPLY"
        nt.links.new(tex_n.outputs["Alpha"], mul_a.inputs[0])
        nt.links.new(vc_n.outputs["Alpha"], mul_a.inputs[1])
        # P1-28: Math ROUND triggers Blender 5.3 glTF exporter alphaMode='MASK' (cutoff 0.5)!
        step_a = nt.nodes.new("ShaderNodeMath")
        step_a.operation = "ROUND"
        nt.links.new(mul_a.outputs["Value"], step_a.inputs[0])
        nt.links.new(vc_n.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(step_a.outputs["Value"], bsdf.inputs["Alpha"])
        nt.links.new(bsdf.outputs["BSDF"], out_m.inputs["Surface"])

        tmp_mesh.materials.clear()
        tmp_mesh.materials.append(tmp_mat)

        tmp_obj = bpy.data.objects.new(f"{shell_obj.name}_GLB_Tmp", tmp_mesh)
        tmp_obj.matrix_world = shell_obj.matrix_world.copy()
        context.scene.collection.objects.link(tmp_obj)

        # Export selected temporary object cleanly
        prev_sel = [o for o in context.view_layer.objects if o.select_get(view_layer=context.view_layer)]
        prev_act = context.view_layer.objects.active
        try:
            for o in context.view_layer.objects:
                o.select_set(o == tmp_obj, view_layer=context.view_layer)
            context.view_layer.objects.active = tmp_obj
            bpy.ops.export_scene.gltf(
                filepath=str(out),
                export_format="GLB",
                use_selection=True,
                export_texcoords=True,
                export_normals=True,
                export_vertex_color="MATERIAL",
                export_materials="EXPORT",
            )
        finally:
            for o in context.view_layer.objects:
                o.select_set(o in prev_sel, view_layer=context.view_layer)
            context.view_layer.objects.active = prev_act

        tri_count = sum(max(1, int(lt) - 2) for lt in loop_totals)
        return {
            "mode": "REALIZED_CARDS",
            "path": str(out),
            "bytes": out.stat().st_size if out.exists() else 0,
            "vertices": len(tmp_mesh.vertices),
            "faces": n_polys,
            "triangles": int(tri_count),
            "attributes": ["TEXCOORD_0", "TEXCOORD_1", "COLOR_0", "NORMAL"],
        }
    finally:
        if tmp_obj is not None:
            bpy.data.objects.remove(tmp_obj, do_unlink=True)
        if tmp_mesh is not None and tmp_mesh.users == 0:
            bpy.data.meshes.remove(tmp_mesh)
        if tmp_mat is not None and tmp_mat.users == 0:
            bpy.data.materials.remove(tmp_mat)


def _rasterize_tri_atlas(
    canvas: np.ndarray,
    uv0: np.ndarray,
    uv1: np.ndarray,
    uv2: np.ndarray,
    auv0: np.ndarray,
    auv1: np.ndarray,
    auv2: np.ndarray,
    col_srgb: tuple,
    atlas_mask: np.ndarray,
    is_underpaint: bool,
) -> None:
    """Vectorized NumPy barycentric triangle rasterizer with seam guard & brush atlas mask (P1-30)."""
    size = canvas.shape[0]
    u_min = min(uv0[0], uv1[0], uv2[0])
    u_max = max(uv0[0], uv1[0], uv2[0])
    v_min = min(uv0[1], uv1[1], uv2[1])
    v_max = max(uv0[1], uv1[1], uv2[1])
    if (u_max - u_min) > 0.45 or (v_max - v_min) > 0.45:
        return
    p0 = uv0 * size
    p1 = uv1 * size
    p2 = uv2 * size
    x0 = max(0, min(size - 1, int(np.floor(min(p0[0], p1[0], p2[0])))))
    x1 = max(x0, min(size - 1, int(np.ceil(max(p0[0], p1[0], p2[0])))))
    y0 = max(0, min(size - 1, int(np.floor(min(p0[1], p1[1], p2[1])))))
    y1 = max(y0, min(size - 1, int(np.ceil(max(p0[1], p1[1], p2[1])))))
    if x1 < x0 or y1 < y0:
        return

    denom = (p1[1] - p2[1]) * (p0[0] - p2[0]) + (p2[0] - p1[0]) * (p0[1] - p2[1])
    if abs(denom) < 1e-6:
        return
    inv_d = 1.0 / denom

    xs = np.arange(x0, x1 + 1, dtype=np.float64) + 0.5
    ys = np.arange(y0, y1 + 1, dtype=np.float64) + 0.5
    gx, gy = np.meshgrid(xs, ys)
    w0 = ((p1[1] - p2[1]) * (gx - p2[0]) + (p2[0] - p1[0]) * (gy - p2[1])) * inv_d
    w1 = ((p2[1] - p0[1]) * (gx - p2[0]) + (p0[0] - p2[0]) * (gy - p2[1])) * inv_d
    w2 = 1.0 - w0 - w1
    inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
    if not np.any(inside):
        return

    if not is_underpaint:
        ah, aw = atlas_mask.shape
        au = np.clip(w0 * auv0[0] + w1 * auv1[0] + w2 * auv2[0], 0.0, 0.9999)
        av = np.clip(w0 * auv0[1] + w1 * auv1[1] + w2 * auv2[1], 0.0, 0.9999)
        ax = np.clip((au * aw).astype(np.int32), 0, aw - 1)
        ay = np.clip((av * ah).astype(np.int32), 0, ah - 1)
        inside = inside & (atlas_mask[ay, ax] >= 0.5)
        if not np.any(inside):
            return

    sub = canvas[y0:y1 + 1, x0:x1 + 1]
    sub[inside] = col_srgb


def export_uv_albedo_texture(
    context,
    target_obj,
    shell_obj,
    output_path: str,
    *,
    texture_size: int = 1024,
    overwrite: bool = False,
) -> dict:
    """Bake painterly stroke shell albedo onto target UV map using per-corner seam-safe triangle rasterization (P1-30)."""
    if bpy is None:
        raise RuntimeError("export_uv_albedo_texture requires Blender (bpy)")

    # P1-31: Canonicalize suffix FIRST, then guard the exact final write path
    norm_path = canonical_export_path(output_path, "UV_TEXTURE")
    require_write_path(norm_path, forbid_symlinks=True)
    out = Path(norm_path)
    if out.exists() and not overwrite:
        raise FileExistsError(f"Output file already exists (set overwrite=True): {out}")
    out.parent.mkdir(parents=True, exist_ok=True)

    size = max(256, min(4096, int(texture_size)))
    mesh = target_obj.data
    n_verts = len(mesh.vertices)
    if n_verts == 0 or len(mesh.polygons) == 0:
        raise ValueError("EMPTY_TARGET: target mesh has no geometry for UV bake")

    co = np.empty(n_verts * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape((n_verts, 3)).astype(np.float64)

    mesh.calc_loop_triangles()
    n_lt = len(mesh.loop_triangles)
    tri_verts = np.empty(n_lt * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", tri_verts)
    tri_verts = tri_verts.reshape((n_lt, 3))
    tri_loops = np.empty(n_lt * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("loops", tri_loops)
    tri_loops = tri_loops.reshape((n_lt, 3))

    uv_layer = mesh.uv_layers.active
    has_uv = uv_layer is not None and len(uv_layer.data) == len(mesh.loops)
    if has_uv:
        uv_flat = np.empty(len(mesh.loops) * 2, dtype=np.float32)
        uv_layer.data.foreach_get("uv", uv_flat)
        loop_uv = uv_flat.reshape((len(mesh.loops), 2)).astype(np.float64)
        tri_uvs = loop_uv[tri_loops]  # (n_lt, 3, 2) preserving EVERY UV seam!
    else:
        cen = co.mean(axis=0)
        d = co - cen
        ln = np.maximum(np.linalg.norm(d, axis=1), 1e-8)
        v_uv = np.stack((
            (np.arctan2(d[:, 1], d[:, 0]) / (2.0 * np.pi)) % 1.0,
            np.clip(np.arccos(np.clip(d[:, 2] / ln, -1.0, 1.0)) / np.pi, 0.0, 1.0),
        ), axis=1)
        tri_uvs = v_uv[tri_verts]

    # Map (v0, v1, v2) -> triangle index for exact per-corner UV + affine tangent Jacobian lookup
    tri_lookup: dict[tuple[int, int, int], int] = {}
    for ti in range(n_lt):
        tri_lookup[(int(tri_verts[ti, 0]), int(tri_verts[ti, 1]), int(tri_verts[ti, 2]))] = ti

    # Precompute 3D->UV linear Jacobian in each triangle's tangent frame (e1_t, e2_t)
    tri_jac = np.zeros((n_lt, 2, 2), dtype=np.float64)  # maps (o1, o2) -> (du, dv)
    for ti in range(n_lt):
        a, b, c = tri_verts[ti]
        e01 = co[b] - co[a]
        e02 = co[c] - co[a]
        l1 = float(np.linalg.norm(e01))
        if l1 < 1e-9:
            continue
        e1 = e01 / l1
        nt = np.cross(e01, e02)
        nln = float(np.linalg.norm(nt))
        if nln < 1e-12:
            continue
        e2 = np.cross(nt / nln, e1)
        x1, y1 = float(np.dot(e01, e1)), float(np.dot(e01, e2))
        x2, y2 = float(np.dot(e02, e1)), float(np.dot(e02, e2))
        det = x1 * y2 - x2 * y1
        if abs(det) < 1e-12:
            continue
        inv_m = np.array([[y2, -y1], [-x2, x1]], dtype=np.float64) / det
        duv = np.array([tri_uvs[ti, 1] - tri_uvs[ti, 0], tri_uvs[ti, 2] - tri_uvs[ti, 0]], dtype=np.float64)  # (2, 2)
        # [o1, o2] @ (inv_m.T @ duv) -> [du, dv]
        tri_jac[ti] = inv_m.T @ duv

    sm = shell_obj.data
    n_sp = len(sm.polygons)
    n_sv = len(sm.vertices)
    pa_v0 = np.empty(n_sv, dtype=np.int32)
    pa_v1 = np.empty(n_sv, dtype=np.int32)
    pa_v2 = np.empty(n_sv, dtype=np.int32)
    pa_bary = np.empty(n_sv * 3, dtype=np.float32)
    pa_off = np.empty(n_sv * 3, dtype=np.float32)
    sm.attributes["pa_v0"].data.foreach_get("value", pa_v0)
    sm.attributes["pa_v1"].data.foreach_get("value", pa_v1)
    sm.attributes["pa_v2"].data.foreach_get("value", pa_v2)
    sm.attributes["pa_bary"].data.foreach_get("vector", pa_bary)
    sm.attributes["pa_offset"].data.foreach_get("vector", pa_off)
    pa_bary = pa_bary.reshape((n_sv, 3))
    pa_off = pa_off.reshape((n_sv, 3))

    # Map each shell vertex into UV space preserving triangle seam corners + ribbon width offset!
    sv_uv = np.zeros((n_sv, 2), dtype=np.float64)
    # Vertex-level fallback for underpaint triangles (which use v0==v1==v2)
    vert_uv_fb = np.zeros((n_verts, 2), dtype=np.float64)
    vert_uv_fb[tri_verts.ravel()] = tri_uvs.reshape((-1, 2))
    for vi in range(n_sv):
        a, b, c = int(pa_v0[vi]), int(pa_v1[vi]), int(pa_v2[vi])
        ti = tri_lookup.get((a, b, c))
        if ti is not None:
            b0, b1, b2 = float(pa_bary[vi, 0]), float(pa_bary[vi, 1]), float(pa_bary[vi, 2])
            base_uv = b0 * tri_uvs[ti, 0] + b1 * tri_uvs[ti, 1] + b2 * tri_uvs[ti, 2]
            duv = pa_off[vi, :2].astype(np.float64) @ tri_jac[ti]
            sv_uv[vi] = base_uv + duv
        else:
            a_c = max(0, min(n_verts - 1, a))
            sv_uv[vi] = vert_uv_fb[a_c]

    f_cols = np.ones((n_sp, 4), dtype=np.float32)
    sc = sm.attributes.get("stroke_color")
    if sc is not None and len(sc.data) == n_sp:
        buf = np.empty(n_sp * 4, dtype=np.float32)
        sc.data.foreach_get("color", buf)
        f_cols = buf.reshape((n_sp, 4))

    f_pass = np.zeros(n_sp, dtype=np.int32)
    sp_a = sm.attributes.get("stroke_pass")
    if sp_a is not None and len(sp_a.data) == n_sp:
        sp_a.data.foreach_get("value", f_pass)

    # Read shell corner atlas UVs & deterministic brush atlas alpha mask
    s_uv_l = sm.uv_layers.get("UVMap") or sm.uv_layers.active
    s_auv = np.zeros((len(sm.loops), 2), dtype=np.float64)
    if s_uv_l is not None and len(s_uv_l.data) == len(sm.loops):
        buf_u = np.empty(len(sm.loops) * 2, dtype=np.float32)
        s_uv_l.data.foreach_get("uv", buf_u)
        s_auv = buf_u.reshape((len(sm.loops), 2)).astype(np.float64)

    seed = 42
    try:
        import json as _json
        from .spec import PAINTERLY_SHELL_PROP
        raw_m = shell_obj.get(PAINTERLY_SHELL_PROP)
        if isinstance(raw_m, str):
            seed = int(_json.loads(raw_m).get("seed", 42))
    except Exception:
        pass
    atlas_mask = generate_brush_atlas_rgba(seed=seed)[:, :, 3]

    # Rasterize every face's triangles in painter pass order with brush atlas mask!
    canvas = np.full((size, size, 4), 0.5, dtype=np.float32)
    canvas[:, :, 3] = 1.0
    order = np.argsort(f_pass, kind="mergesort")
    l_starts = np.empty(n_sp, dtype=np.int32)
    l_totals = np.empty(n_sp, dtype=np.int32)
    sm.polygons.foreach_get("loop_start", l_starts)
    sm.polygons.foreach_get("loop_total", l_totals)
    l_verts = np.empty(len(sm.loops), dtype=np.int32)
    sm.loops.foreach_get("vertex_index", l_verts)

    for fi in order:
        st = int(l_starts[fi])
        cnt = int(l_totals[fi])
        if cnt < 3:
            continue
        is_up = int(f_pass[fi]) < 0
        col_lin = f_cols[fi]
        col_srgb = (*linear_to_srgb(col_lin[:3]), 1.0)
        if is_up and cnt == 3:
            # Exact per-corner target triangle UV for underpaint triangles (zero seam bleed!)
            v0, v1, v2 = int(pa_v0[l_verts[st]]), int(pa_v0[l_verts[st + 1]]), int(pa_v0[l_verts[st + 2]])
            ti = tri_lookup.get((v0, v1, v2))
            if ti is not None:
                uvs = tri_uvs[ti] % 1.0
            else:
                uvs = sv_uv[l_verts[st:st + 3]] % 1.0
            _rasterize_tri_atlas(
                canvas, uvs[0], uvs[1], uvs[2],
                s_auv[st], s_auv[st + 1], s_auv[st + 2],
                col_srgb, atlas_mask, True,
            )
            continue

        uvs_f = sv_uv[l_verts[st:st + cnt]] % 1.0
        for k in range(1, cnt - 1):
            _rasterize_tri_atlas(
                canvas, uvs_f[0], uvs_f[k], uvs_f[k + 1],
                s_auv[st], s_auv[st + k], s_auv[st + k + 1],
                col_srgb, atlas_mask, False,
            )

    img = bpy.data.images.new(f"{target_obj.name}_PainterlyAlbedo", width=size, height=size, alpha=True)
    try:
        img.pixels.foreach_set(canvas.ravel())
        img.filepath_raw = str(out)
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)

    return {
        "mode": "UV_TEXTURE",
        "path": str(out),
        "bytes": out.stat().st_size if out.exists() else 0,
        "texture_size": size,
        "used_existing_uv": bool(has_uv),
    }
