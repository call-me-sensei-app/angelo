# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV texture, material, vertex-color, and Sobel detail-map extractor for Mesh-to-3DGS."""

from collections import OrderedDict
import math

import numpy as np

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from . import sampler_math as sm

# Bounded LRU cache of Sobel detail maps keyed by immutable image identity so F9 redo tweaks
# do not recompute 4K gradient maps. Dirty (being painted) images bypass the cache.
_DETAIL_MAP_CACHE = OrderedDict()
_DETAIL_MAP_CACHE_MAX = 8


def _image_is_linear(image):
    """Return True if Blender stores linear (scene-referred or non-color) pixels for ``image``."""
    if image is None:
        return False
    cs = str(getattr(getattr(image, "colorspace_settings", None), "name", "sRGB") or "sRGB").lower()
    if "srgb" in cs and "linear" not in cs:
        return False
    if any(tok in cs for tok in ("linear", "raw", "non-color", "xyz", "aces", "agx", "rec.709", "rec.2020")):
        return True
    return bool(getattr(image, "is_float", False))


def _extract_image_rgba(image, warnings_out=None):
    """Read a Blender ``Image`` into a contiguous ``(H, W, 4)`` float32 sRGB array in ``[0, 1]``."""
    if image is None:
        return None
    if str(getattr(image, "source", "") or "") == "TILED":
        if warnings_out is not None:
            warnings_out.append(
                f"Image '{image.name}' is a UDIM tiled texture; sampling primary tile (0..1 UV) only."
            )
    w, h = int(getattr(image, "size", (0, 0))[0]), int(getattr(image, "size", (0, 0))[1])
    if w <= 0 or h <= 0:
        if warnings_out is not None:
            warnings_out.append(f"Image '{image.name}' has zero size or failed to load; falling back to shader color.")
        return None
    pixels = getattr(image, "pixels", None)
    if pixels is None:
        return None
    n_len = len(pixels)
    if n_len <= 0:
        if warnings_out is not None:
            warnings_out.append(f"Image '{image.name}' has no pixel buffer; falling back to shader color.")
        return None
    ch = n_len // (w * h)
    if ch not in (1, 2, 3, 4) or ch * w * h != n_len:
        ch = 4
        n_len = w * h * 4
    buf = np.empty(n_len, dtype=np.float32)
    try:
        pixels.foreach_get(buf)
    except Exception:
        if warnings_out is not None:
            warnings_out.append(f"Failed to read pixel buffer from image '{image.name}'; falling back to shader color.")
        return None
    arr = buf.reshape(h, w, ch)
    if ch == 4:
        rgba = arr
    elif ch == 3:
        rgba = np.concatenate([arr, np.ones((h, w, 1), dtype=np.float32)], axis=2)
    elif ch == 2:
        rgba = np.concatenate([arr[:, :, 0:1], arr[:, :, 0:1], arr[:, :, 0:1], arr[:, :, 1:2]], axis=2)
    else:
        rgba = np.concatenate([arr, arr, arr, np.ones((h, w, 1), dtype=np.float32)], axis=2)
    rgba = np.nan_to_num(rgba, nan=0.0, posinf=1.0, neginf=0.0)
    if _image_is_linear(image):
        rgba = rgba.copy()
        rgba[:, :, :3] = sm.linear_to_srgb(rgba[:, :, :3])
    return np.clip(rgba, 0.0, 1.0).astype(np.float32, copy=False)


def _get_cached_detail_map(image, rgba):
    """Compute or retrieve a Sobel detail map for ``image`` using a bounded LRU cache."""
    is_dirty = bool(getattr(image, "is_dirty", False))
    if is_dirty:
        return sm.compute_image_detail_map(rgba)
    pf = getattr(image, "packed_file", None)
    packed_sz = len(pf.data) if (pf is not None and getattr(pf, "data", None) is not None) else 0
    cache_key = (
        getattr(image, "session_uid", id(image)),
        str(getattr(image, "name", "")),
        int(rgba.shape[1]),
        int(rgba.shape[0]),
        packed_sz,
        str(getattr(image, "filepath_raw", "")),
    )
    cached = _DETAIL_MAP_CACHE.get(cache_key)
    if cached is not None:
        _DETAIL_MAP_CACHE.move_to_end(cache_key)
        return cached
    det = sm.compute_image_detail_map(rgba)
    _DETAIL_MAP_CACHE[cache_key] = det
    while len(_DETAIL_MAP_CACHE) > _DETAIL_MAP_CACHE_MAX:
        _DETAIL_MAP_CACHE.popitem(last=False)
    return det


def _trace_uv_transform(vec_sock, depth=0, visited=None):
    """Trace upstream ``ShaderNodeMapping`` and ``ShaderNodeUVMap`` from a ``TEX_IMAGE`` Vector socket."""
    if vec_sock is None or depth > 6 or not getattr(vec_sock, "is_linked", False):
        return None, None
    if visited is None:
        visited = set()
    node = vec_sock.links[0].from_node
    if node is None or node in visited:
        return None, None
    visited.add(node)
    ntype = getattr(node, "type", "")
    if ntype == "UVMAP":
        uv_name = str(getattr(node, "uv_map", "") or "")
        return (uv_name or None), None
    if ntype == "MAPPING":
        loc_inp = node.inputs.get("Location") if hasattr(node.inputs, "get") else None
        rot_inp = node.inputs.get("Rotation") if hasattr(node.inputs, "get") else None
        sc_inp = node.inputs.get("Scale") if hasattr(node.inputs, "get") else None
        loc = tuple(float(v) for v in loc_inp.default_value[:3]) if loc_inp is not None else (0.0, 0.0, 0.0)
        rot = tuple(float(v) for v in rot_inp.default_value[:3]) if rot_inp is not None else (0.0, 0.0, 0.0)
        scale = tuple(float(v) for v in sc_inp.default_value[:3]) if sc_inp is not None else (1.0, 1.0, 1.0)
        vtype = str(getattr(node, "vector_type", "POINT") or "POINT")
        uv_name, _inner_map = _trace_uv_transform(node.inputs.get("Vector") if hasattr(node.inputs, "get") else None, depth + 1, set(visited))
        return uv_name, (loc, rot, scale, vtype)
    for inp in getattr(node, "inputs", ()):
        if getattr(inp, "type", "") == "VECTOR" and getattr(inp, "is_linked", False):
            uv_name, mapping = _trace_uv_transform(inp, depth + 1, set(visited))
            if uv_name is not None or mapping is not None:
                return uv_name, mapping
    return None, None


def _apply_uv_mapping(uvs, mapping):
    """Apply Blender ``ShaderNodeMapping`` (2D Location / Z-Rotation / Scale) to ``(N, 2)`` UVs."""
    if mapping is None:
        return uvs
    loc, rot, scale, vtype = mapping
    u = uvs[:, 0].astype(np.float64)
    v = uvs[:, 1].astype(np.float64)
    sx, sy = float(scale[0]), float(scale[1])
    rz = float(rot[2])
    lx, ly = float(loc[0]), float(loc[1])
    c, s = math.cos(rz), math.sin(rz)
    if vtype == "TEXTURE":
        # TEXTURE mode applies the inverse TRS transform to sample coordinates.
        u = u - lx
        v = v - ly
        ur = c * u + s * v
        vr = -s * u + c * v
        u = ur / (sx if abs(sx) > 1e-8 else 1.0)
        v = vr / (sy if abs(sy) > 1e-8 else 1.0)
    else:
        # POINT / VECTOR mode: Scale -> Rotate(Z) -> Translate.
        u = u * sx
        v = v * sy
        ur = c * u - s * v
        vr = s * u + c * v
        if vtype == "POINT":
            u = ur + lx
            v = vr + ly
        else:
            u, v = ur, vr
    return np.column_stack([u, v]).astype(np.float32)


def _trace_color_source(sock, depth=0, visited=None):
    """Walk a shader color socket upstream to find an ``Image`` texture, UV metadata, and linear RGB tint."""
    if sock is None or depth > 8:
        return None
    if visited is None:
        visited = set()
    if not getattr(sock, "is_linked", False):
        dv = getattr(sock, "default_value", None)
        if dv is not None and len(dv) >= 3:
            return {
                "image": None,
                "tint": np.array([float(dv[0]), float(dv[1]), float(dv[2])], dtype=np.float32),
                "uv_map": None,
                "mapping": None,
                "extension": "REPEAT",
            }
        return None

    link = sock.links[0]
    node = link.from_node
    if node is None or node in visited:
        return None
    visited.add(node)
    ntype = getattr(node, "type", "")

    if ntype == "TEX_IMAGE":
        vec_sock = node.inputs.get("Vector") if hasattr(node.inputs, "get") else None
        uv_name, mapping = _trace_uv_transform(vec_sock)
        ext = str(getattr(node, "extension", "REPEAT") or "REPEAT").upper()
        if ext not in {"REPEAT", "EXTEND", "CLIP"}:
            ext = "REPEAT"
        return {
            "image": getattr(node, "image", None),
            "tint": np.ones(3, dtype=np.float32),
            "uv_map": uv_name,
            "mapping": mapping,
            "extension": ext,
        }

    if ntype == "RGB":
        dv = node.outputs[0].default_value
        return {
            "image": None,
            "tint": np.array([float(dv[0]), float(dv[1]), float(dv[2])], dtype=np.float32),
            "uv_map": None,
            "mapping": None,
            "extension": "REPEAT",
        }

    if ntype in {"MIX", "MIX_RGB"}:
        # Handle Blender 4/5 ShaderNodeMix (data_type='RGBA': inputs 6 & 7) and legacy MixRGB (inputs 1 & 2).
        c_inputs = [inp for inp in node.inputs if getattr(inp, "type", "") == "RGBA" and getattr(inp, "enabled", True)]
        if len(c_inputs) >= 2:
            src_a = _trace_color_source(c_inputs[0], depth + 1, set(visited))
            src_b = _trace_color_source(c_inputs[1], depth + 1, set(visited))
            img_a = src_a["image"] if src_a else None
            col_a = src_a["tint"] if src_a else None
            img_b = src_b["image"] if src_b else None
            col_b = src_b["tint"] if src_b else None
            blend = getattr(node, "blend_type", "MIX")
            fac_sock = next((inp for inp in node.inputs if inp.name in {"Factor", "Fac"} and getattr(inp, "enabled", True)), None)
            fac = float(getattr(fac_sock, "default_value", 0.5)) if (fac_sock is not None and not fac_sock.is_linked) else 0.5
            fac = max(0.0, min(1.0, fac))
            if img_a is not None and img_b is None:
                tint = col_a if col_a is not None else np.ones(3, dtype=np.float32)
                if blend == "MULTIPLY" and col_b is not None:
                    tint = tint * ((1.0 - fac) + fac * col_b)
                return {**src_a, "tint": tint}
            if img_b is not None and img_a is None:
                tint = col_b if col_b is not None else np.ones(3, dtype=np.float32)
                if blend == "MULTIPLY" and col_a is not None:
                    tint = tint * ((1.0 - fac) + fac * col_a)
                return {**src_b, "tint": tint}
            if img_a is not None:
                return src_a
            if col_a is not None and col_b is not None:
                if blend == "MULTIPLY":
                    tint = col_a * ((1.0 - fac) + fac * col_b)
                else:
                    tint = col_a * (1.0 - fac) + col_b * fac
                return {"image": None, "tint": tint, "uv_map": None, "mapping": None, "extension": "REPEAT"}
            return src_a if src_a is not None else src_b

    # Pass-through color adjustment / group nodes (HueSat, BrightContrast, Gamma, ColorRamp, etc.)
    for inp in node.inputs:
        if getattr(inp, "type", "") in {"RGBA", "VALUE"} and getattr(inp, "is_linked", False):
            res = _trace_color_source(inp, depth + 1, set(visited))
            if res is not None:
                return res
    return None


def _resolve_material_color_source(mat):
    """Return a descriptor dict ``{image, tint (linear RGB), uv_map, mapping, extension}`` for a Material."""
    default_desc = {
        "image": None,
        "tint": np.array([0.48, 0.48, 0.48], dtype=np.float32),  # ~0.72 sRGB
        "uv_map": None,
        "mapping": None,
        "extension": "REPEAT",
    }
    if mat is None:
        return default_desc
    if getattr(mat, "use_nodes", False) and mat.node_tree is not None:
        nt = mat.node_tree
        out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and getattr(n, "is_active_output", False)), None)
        if out_node is None:
            out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
        surf_node = None
        if out_node is not None and out_node.inputs["Surface"].is_linked:
            surf_node = out_node.inputs["Surface"].links[0].from_node
        if surf_node is None:
            surf_node = next((n for n in nt.nodes if n.type in {"BSDF_PRINCIPLED", "EMISSION", "BSDF_DIFFUSE"}), None)
        if surf_node is not None:
            # Unwrap MixShader -> follow first linked shader branch with color
            for _ in range(4):
                if surf_node.type == "MIX_SHADER":
                    linked = [inp.links[0].from_node for inp in surf_node.inputs[1:3] if inp.is_linked]
                    if not linked:
                        break
                    surf_node = linked[0]
                else:
                    break
            for sock_name in ("Base Color", "Color"):
                if sock_name in surf_node.inputs:
                    res = _trace_color_source(surf_node.inputs[sock_name])
                    if res is not None:
                        if res["tint"] is None:
                            res["tint"] = np.ones(3, dtype=np.float32)
                        return res
    dc = getattr(mat, "diffuse_color", (0.48, 0.48, 0.48, 1.0))
    return {
        "image": None,
        "tint": np.array([float(dc[0]), float(dc[1]), float(dc[2])], dtype=np.float32),
        "uv_map": None,
        "mapping": None,
        "extension": "REPEAT",
    }


def _read_mesh_colors(mesh):
    """Read active color attribute as ``(domain, srgb_colors)`` where domain is ``'POINT'`` or ``'CORNER'``.

    Blender stores mesh color attribute ``.color`` values in scene-linear space; we convert RGB to sRGB
    so Cycles ``radiance:base`` (which decodes sRGB via ``color_srgb_to_linear_v3``) matches the viewport.
    """
    ca = getattr(mesh, "color_attributes", None)
    if not ca or not ca.active_color:
        return None, None
    attr = ca.active_color
    dom = str(getattr(attr, "domain", ""))
    if dom == "POINT" and len(mesh.vertices) > 0:
        flat = np.empty(len(mesh.vertices) * 4, dtype=np.float32)
        attr.data.foreach_get("color", flat)
        arr = flat.reshape(-1, 4)
        arr[:, :3] = sm.linear_to_srgb(arr[:, :3])
        return "POINT", arr
    if dom == "CORNER" and len(mesh.loops) > 0:
        flat = np.empty(len(mesh.loops) * 4, dtype=np.float32)
        attr.data.foreach_get("color", flat)
        arr = flat.reshape(-1, 4)
        arr[:, :3] = sm.linear_to_srgb(arr[:, :3])
        return "CORNER", arr
    return None, None


def _read_uv_layer_tris(mesh, tri_loops, uv_name=None):
    """Read a named (or active) UV layer as ``(T, 3, 2)`` float32 array, or None if unavailable."""
    uvs = getattr(mesh, "uv_layers", None)
    if not uvs or len(mesh.loops) <= 0:
        return None
    layer = uvs.get(uv_name) if uv_name else None
    if layer is None:
        layer = uvs.active
    if layer is None:
        return None
    uv_flat = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    layer.data.foreach_get("uv", uv_flat)
    return uv_flat.reshape(-1, 2)[tri_loops]


def extract_mesh_sampling_data(mesh_obj, *, use_uv_textures=True, use_evaluated_mesh=True, depsgraph=None):
    """Extract local-space mesh triangles, sRGB UV/color callback, and per-triangle texture detail scores.

    Returns a dict with ``verts``, ``tris``, ``tri_detail_scores``, ``tri_colors_fn``, ``vertex_colors``,
    ``has_uv_textures``, ``texture_names``, ``vertex_count``, ``triangle_count``, and ``warnings``.
    """
    if bpy is None:
        raise RuntimeError("extract_mesh_sampling_data requires Blender (bpy).")

    eval_obj = None
    temp_mesh = None
    warnings = []
    try:
        if use_evaluated_mesh:
            dg = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
            eval_obj = mesh_obj.evaluated_get(dg)
            temp_mesh = eval_obj.to_mesh()
            mesh = temp_mesh
        else:
            mesh = mesh_obj.data

        mesh.calc_loop_triangles()
        nv = len(mesh.vertices)
        nt = len(mesh.loop_triangles)
        if nv == 0 or nt == 0:
            raise ValueError(f"Mesh {mesh_obj.name!r} has no triangles.")

        v_flat = np.empty(nv * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", v_flat)
        verts = v_flat.reshape(nv, 3).astype(np.float64)

        t_flat = np.empty(nt * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", t_flat)
        tris = t_flat.reshape(nt, 3).astype(np.int64)

        lt_loops = np.empty(nt * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("loops", lt_loops)
        tri_loops = lt_loops.reshape(nt, 3)

        tri_mat_idx = np.empty(nt, dtype=np.int32)
        mesh.loop_triangles.foreach_get("material_index", tri_mat_idx)

        # Active UV layer cache (plus named UV layers referenced by ShaderNodeUVMap)
        uv_layer_cache = {}
        active_tri_uvs = _read_uv_layer_tris(mesh, tri_loops, None) if use_uv_textures else None
        if active_tri_uvs is not None:
            uv_layer_cache[None] = active_tri_uvs

        # Read active color attribute (already converted to sRGB for Cycles radiance:base)
        col_domain, raw_cols = _read_mesh_colors(mesh)
        tri_corner_cols = raw_cols[tri_loops, :3] if (col_domain == "CORNER" and raw_cols is not None) else None
        point_cols = raw_cols[:, :3] if (col_domain == "POINT" and raw_cols is not None) else None

        # Resolve per-slot materials and extract unique images + Sobel detail maps
        mats = list(mesh.materials) if getattr(mesh, "materials", None) else []
        slot_sources = []
        image_cache = {}
        texture_names = []
        any_material_has_image = False
        if use_uv_textures and mats:
            for mat in mats:
                desc = _resolve_material_color_source(mat)
                img = desc["image"]
                tint_lin = desc["tint"]
                uv_map_name = desc["uv_map"]
                mapping = desc["mapping"]
                extension = desc["extension"]
                if img is not None:
                    any_material_has_image = True
                    key = (getattr(img, "session_uid", id(img)), str(getattr(img, "name", "")))
                    if key not in image_cache:
                        rgba = _extract_image_rgba(img, warnings_out=warnings)
                        if rgba is not None:
                            det = _get_cached_detail_map(img, rgba)
                            image_cache[key] = (rgba[:, :, :3], det)
                            texture_names.append(img.name)
                        else:
                            image_cache[key] = None
                    if image_cache[key] is not None:
                        if uv_map_name and uv_map_name not in uv_layer_cache:
                            uv_layer_cache[uv_map_name] = _read_uv_layer_tris(mesh, tri_loops, uv_map_name)
                        slot_sources.append((key, tint_lin, uv_map_name, mapping, extension))
                        continue
                slot_sources.append((None, tint_lin, None, None, "REPEAT"))
        elif mats:
            for mat in mats:
                desc = _resolve_material_color_source(mat)
                slot_sources.append((None, desc["tint"], None, None, "REPEAT"))

        has_uv_tex = bool(
            any(
                img_key is not None and (uv_layer_cache.get(uv_name) is not None or active_tri_uvs is not None)
                for img_key, _tint, uv_name, _map, _ext in slot_sources
            )
        )
        if use_uv_textures and any_material_has_image and active_tri_uvs is None and not has_uv_tex:
            warnings.append(
                f"Mesh '{mesh_obj.name}' has image textures but no UV map; falling back to shader/vertex colors."
            )

        # Precompute per-triangle texture detail scores (4-point UV probe: 3 corners + centroid -> max)
        tri_detail_scores = np.zeros(nt, dtype=np.float32)
        if has_uv_tex:
            for slot_i, (img_key, _tint, uv_name, mapping, extension) in enumerate(slot_sources):
                if img_key is None:
                    continue
                t_uvs = uv_layer_cache.get(uv_name) if uv_name else active_tri_uvs
                if t_uvs is None:
                    t_uvs = active_tri_uvs
                if t_uvs is None:
                    continue
                mask = tri_mat_idx == slot_i
                if not mask.any():
                    continue
                _rgb_arr, det_arr = image_cache[img_key]
                uvs_s = t_uvs[mask]  # (K, 3, 2)
                c_uv = uvs_s.mean(axis=1)
                d0 = sm.sample_image_bilinear(det_arr, _apply_uv_mapping(uvs_s[:, 0, :], mapping), extension=extension)
                d1 = sm.sample_image_bilinear(det_arr, _apply_uv_mapping(uvs_s[:, 1, :], mapping), extension=extension)
                d2 = sm.sample_image_bilinear(det_arr, _apply_uv_mapping(uvs_s[:, 2, :], mapping), extension=extension)
                dc = sm.sample_image_bilinear(det_arr, _apply_uv_mapping(c_uv, mapping), extension=extension)
                tri_detail_scores[mask] = np.maximum(np.maximum(d0, d1), np.maximum(d2, dc))
        elif tri_corner_cols is not None:
            # Color variation across triangle corners acts as vertex-color detail cue
            span = np.max(tri_corner_cols, axis=1) - np.min(tri_corner_cols, axis=1)
            tri_detail_scores = np.clip(np.linalg.norm(span, axis=1) * 2.0, 0.0, 1.0).astype(np.float32)
        elif point_cols is not None:
            tc = point_cols[tris]
            span = np.max(tc, axis=1) - np.min(tc, axis=1)
            tri_detail_scores = np.clip(np.linalg.norm(span, axis=1) * 2.0, 0.0, 1.0).astype(np.float32)

        def _tri_colors_fn(chosen, a_b, u_b, v_b):
            n_c = len(chosen)
            out_rgb = np.full((n_c, 3), 0.72, dtype=np.float32)
            out_det = np.zeros(n_c, dtype=np.float32)

            if point_cols is not None:
                ct = tris[chosen]
                out_rgb = (
                    a_b[:, None] * point_cols[ct[:, 0]]
                    + u_b[:, None] * point_cols[ct[:, 1]]
                    + v_b[:, None] * point_cols[ct[:, 2]]
                ).astype(np.float32)
            elif tri_corner_cols is not None:
                cc = tri_corner_cols[chosen]
                out_rgb = (
                    a_b[:, None] * cc[:, 0]
                    + u_b[:, None] * cc[:, 1]
                    + v_b[:, None] * cc[:, 2]
                ).astype(np.float32)

            if slot_sources:
                m_idx = tri_mat_idx[chosen]
                for slot_i, (img_key, tint_lin, uv_name, mapping, extension) in enumerate(slot_sources):
                    mask = m_idx == slot_i
                    if not mask.any():
                        continue
                    t_uvs = uv_layer_cache.get(uv_name) if uv_name else active_tri_uvs
                    if t_uvs is None:
                        t_uvs = active_tri_uvs
                    if img_key is not None and t_uvs is not None:
                        rgb_arr, det_arr = image_cache[img_key]
                        tu = t_uvs[chosen[mask]]
                        uv_pts = (
                            a_b[mask, None] * tu[:, 0, :]
                            + u_b[mask, None] * tu[:, 1, :]
                            + v_b[mask, None] * tu[:, 2, :]
                        )
                        uv_pts = _apply_uv_mapping(uv_pts, mapping)
                        sampled_srgb = sm.sample_image_bilinear(rgb_arr, uv_pts, extension=extension)
                        if tint_lin is not None and not np.allclose(tint_lin, 1.0, atol=1e-4):
                            # Tint is scene-linear while sampled_srgb is sRGB -> multiply in linear space!
                            sampled_srgb = sm.linear_to_srgb(sm.srgb_to_linear(sampled_srgb) * tint_lin[None, :])
                        out_rgb[mask] = np.clip(sampled_srgb, 0.0, 1.0)
                        out_det[mask] = sm.sample_image_bilinear(det_arr, uv_pts, extension=extension)
                    elif point_cols is None and tri_corner_cols is None and tint_lin is not None:
                        out_rgb[mask] = sm.linear_to_srgb(tint_lin)[None, :]
            return out_rgb, out_det

        return {
            "verts": verts,
            "tris": tris,
            "tri_detail_scores": tri_detail_scores,
            "tri_colors_fn": _tri_colors_fn,
            "vertex_colors": point_cols,
            "has_uv_textures": has_uv_tex,
            "texture_names": texture_names,
            "vertex_count": nv,
            "triangle_count": nt,
            "warnings": warnings,
        }
    finally:
        if eval_obj is not None and temp_mesh is not None:
            eval_obj.to_mesh_clear()
