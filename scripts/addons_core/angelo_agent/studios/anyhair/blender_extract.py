# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 evaluated mesh, UV, vertex-color, texture & scalp-mask extraction for native AnyHair."""

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

from ...refusal_codes import RefusalError

_IMAGE_CACHE_MAX = 8
_MAX_TEX_DIM = 2048


def _trace_image_from_socket(socket, *, max_depth=12):
    """Walk upstream shader links to find the driving ``TEX_IMAGE`` node and its UV map name."""
    if socket is None or not socket.is_linked:
        return None, ""
    seen = set()
    stack = [socket.links[0].from_node]
    while stack and len(seen) < max_depth:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None:
            uv_name = _trace_uv_map_name(node.inputs.get("Vector"))
            return node.image, uv_name
        for inp in node.inputs:
            if inp.is_linked:
                stack.append(inp.links[0].from_node)
    return None, ""


def _trace_uv_map_name(vec_socket, max_depth=8):
    if vec_socket is None or not vec_socket.is_linked:
        return ""
    seen = set()
    stack = [vec_socket.links[0].from_node]
    while stack and len(seen) < max_depth:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        if node.type == "UVMAP":
            return str(getattr(node, "uv_map", "") or "")
        for inp in node.inputs:
            if inp.is_linked:
                stack.append(inp.links[0].from_node)
    return ""


def _read_image_rgba32f(img, *, is_normal=False):
    """Read a Blender ``Image`` into a contiguous float32 ``(H, W, 4)`` array with V=0 first."""
    if img is None:
        return None
    w, h = int(img.size[0]), int(img.size[1])
    if w <= 0 or h <= 0:
        return None
    raw = np.empty(w * h * 4, dtype=np.float32)
    try:
        img.pixels.foreach_get(raw)
    except Exception:
        return None
    arr = np.nan_to_num(raw.reshape(h, w, 4), nan=0.5 if is_normal else 0.0, posinf=1.0, neginf=0.0)
    # Downsample oversized 4K/8K textures by integer stride so C++ sampling stays fast & lean.
    step = max(1, max(w, h) // _MAX_TEX_DIM)
    if step > 1:
        arr = np.ascontiguousarray(arr[::step, ::step, :])
        h, w = int(arr.shape[0]), int(arr.shape[1])
    if is_normal:
        arr = np.ascontiguousarray(np.clip(arr, 0.0, 1.0), dtype=np.float32)
        enc = "NORMAL_GL"
    else:
        arr = np.ascontiguousarray(np.maximum(arr, 0.0), dtype=np.float32)
        cs = str(getattr(getattr(img, "colorspace_settings", None), "name", "sRGB") or "sRGB").lower()
        enc = "SRGB" if cs in {"srgb", "display p3"} else "LINEAR"
    return {"width": w, "height": h, "pixels_rgba": arr, "encoding": enc, "wrap": "REPEAT"}


def _extract_materials(mesh_data):
    """Return ``(materials_list, base_uv_name, normal_uv_name)`` matching ``MtgMaterialView``."""
    mats = list(getattr(mesh_data, "materials", ()) or ())
    if not mats:
        return [], "", ""
    out = []
    base_uv = ""
    normal_uv = ""
    img_cache = {}

    def _cached(im, is_nrm):
        key = (im.name, bool(is_nrm))
        if key not in img_cache:
            if len(img_cache) >= _IMAGE_CACHE_MAX:
                img_cache.pop(next(iter(img_cache)))
            img_cache[key] = _read_image_rgba32f(im, is_normal=is_nrm)
        return img_cache[key]

    for mat in mats:
        entry = {"base_color_linear_rgb": (0.18, 0.11, 0.07)}
        if mat is not None:
            dc = tuple(float(c) for c in mat.diffuse_color[:3])
            entry["base_color_linear_rgb"] = dc
            nt = getattr(mat, "node_tree", None)
            if nt is not None:
                bsdf = None
                out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and getattr(n, "is_active_output", True)), None)
                if out_node is not None and out_node.inputs.get("Surface") and out_node.inputs["Surface"].is_linked:
                    bsdf = out_node.inputs["Surface"].links[0].from_node
                if bsdf is None or bsdf.type not in {"BSDF_PRINCIPLED", "BSDF_DIFFUSE", "EMISSION"}:
                    bsdf = next((n for n in nt.nodes if n.type in {"BSDF_PRINCIPLED", "BSDF_DIFFUSE", "EMISSION"}), None)
                if bsdf is not None:
                    bc_sock = bsdf.inputs.get("Base Color") or bsdf.inputs.get("Color")
                    if bc_sock is not None:
                        if bc_sock.is_linked:
                            im, uvn = _trace_image_from_socket(bc_sock)
                            if im is not None:
                                tex = _cached(im, False)
                                if tex is not None:
                                    entry["base_color"] = tex
                                    if not base_uv and uvn:
                                        base_uv = uvn
                        elif hasattr(bc_sock, "default_value") and len(bc_sock.default_value) >= 3:
                            entry["base_color_linear_rgb"] = tuple(float(c) for c in bc_sock.default_value[:3])
                    n_sock = bsdf.inputs.get("Normal")
                    if n_sock is not None and n_sock.is_linked:
                        nim, nuvn = _trace_image_from_socket(n_sock)
                        if nim is not None:
                            ntex = _cached(nim, True)
                            if ntex is not None:
                                entry["normal_gl"] = ntex
                                if not normal_uv and nuvn:
                                    normal_uv = nuvn
        out.append(entry)
    return out, base_uv, normal_uv


def _rebase_origin(verts_f64):
    """Rebase coordinates far from origin (>50 m) so float32 C++ math retains sub-millimetre precision."""
    if len(verts_f64) == 0:
        return np.zeros((0, 3), dtype=np.float32), np.zeros(3, dtype=np.float64)
    center = 0.5 * (verts_f64.min(axis=0) + verts_f64.max(axis=0))
    if float(np.linalg.norm(center)) > 50.0:
        rebased = (verts_f64 - center[None, :]).astype(np.float32)
        return rebased, center.astype(np.float64)
    return verts_f64.astype(np.float32), np.zeros(3, dtype=np.float64)


def extract_mesh_for_anyhair(obj, *, extract_appearance=True, uv_only=False, origin_offset=None,
                             vertex_group_name=None, depsgraph=None):
    """Extract evaluated world-space triangulated mesh, UVs, colors, materials & optional scalp face mask.

    Handles reflected transforms (negative determinant -> swaps triangle winding) and far-origin rebasing.
    Returns a dict ready to feed into ``solve_volumetric_head_groom`` / ``solve_hair_cards_v2``.
    """
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise RefusalError("anyhair: expected a valid Blender MESH object", code="VALIDATION")
    mw = obj.matrix_world.copy()
    det = float(mw.determinant())
    if abs(det) < 1e-12:
        raise RefusalError(f"anyhair: object '{obj.name}' has a singular (zero-scale) transform", code="VALIDATION")
    reflected = det < 0.0

    src_obj = obj
    mesh_tmp = None
    try:
        if depsgraph is None:
            try:
                depsgraph = bpy.context.evaluated_depsgraph_get()
            except Exception:
                depsgraph = None
        if depsgraph is not None and (len(getattr(obj, "modifiers", ())) > 0 or getattr(obj.data, "shape_keys", None)):
            ev = obj.evaluated_get(depsgraph)
            if ev is not None:
                mesh_tmp = ev.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
                src_obj = ev
        me = mesh_tmp if mesh_tmp is not None else obj.data
        if len(me.vertices) == 0 or len(me.polygons) == 0:
            raise RefusalError(f"anyhair: mesh '{obj.name}' has no faces", code="VALIDATION")

        me.calc_loop_triangles()
        nv = len(me.vertices)
        nt = len(me.loop_triangles)
        if nt == 0:
            raise RefusalError(f"anyhair: mesh '{obj.name}' triangulated to 0 triangles", code="VALIDATION")

        co_local = np.empty(nv * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co_local)
        co_local = co_local.reshape(nv, 3).astype(np.float64)
        m_arr = np.asarray(mw, dtype=np.float64)
        verts_w = co_local @ m_arr[:3, :3].T + m_arr[:3, 3][None, :]
        if origin_offset is not None:
            off = np.asarray(origin_offset, dtype=np.float64).reshape(3)
            verts_f32 = (verts_w - off[None, :]).astype(np.float32)
        else:
            verts_f32, off = _rebase_origin(verts_w)

        tri_v = np.empty(nt * 3, dtype=np.int32)
        tri_l = np.empty(nt * 3, dtype=np.int32)
        tri_p = np.empty(nt, dtype=np.int32)
        me.loop_triangles.foreach_get("vertices", tri_v)
        me.loop_triangles.foreach_get("loops", tri_l)
        me.loop_triangles.foreach_get("polygon_index", tri_p)
        tris = tri_v.reshape(nt, 3)
        t_loops = tri_l.reshape(nt, 3)
        if reflected:
            tris = tris[:, [0, 2, 1]].copy()
            t_loops = t_loops[:, [0, 2, 1]].copy()

        materials, base_uv_name, normal_uv_name = ([], "", "")
        tri_mat_slot = None
        tri_uv = None
        normal_uv = None
        colors_rgba = None
        color_domain = "NONE"

        if extract_appearance and not uv_only:
            materials, base_uv_name, normal_uv_name = _extract_materials(me)
            if materials:
                poly_mats = np.empty(len(me.polygons), dtype=np.int32)
                me.polygons.foreach_get("material_index", poly_mats)
                tri_mat_slot = np.clip(poly_mats[tri_p], 0, len(materials) - 1).astype(np.int32)

        if extract_appearance or uv_only:
            uv_layers = me.uv_layers
            uv_primary = (uv_layers.get(base_uv_name) if base_uv_name else None) or uv_layers.active
            if uv_primary is not None and len(uv_primary.data) == len(me.loops):
                uv_buf = np.empty(len(me.loops) * 2, dtype=np.float32)
                uv_primary.data.foreach_get("uv", uv_buf)
                uv_all = uv_buf.reshape(-1, 2)
                tri_uv = uv_all[t_loops].reshape(nt, 6).astype(np.float32)
            uv_norm = (uv_layers.get(normal_uv_name) if normal_uv_name else None)
            if not uv_only and uv_norm is not None and uv_norm != uv_primary and len(uv_norm.data) == len(me.loops):
                nuv_buf = np.empty(len(me.loops) * 2, dtype=np.float32)
                uv_norm.data.foreach_get("uv", nuv_buf)
                normal_uv = nuv_buf.reshape(-1, 2)[t_loops].reshape(nt, 6).astype(np.float32)

        if extract_appearance and not uv_only:
            ca = me.color_attributes.active_color or (me.color_attributes[0] if len(me.color_attributes) > 0 else None)
            if ca is not None:
                if ca.domain == "POINT" and len(ca.data) == nv:
                    cbuf = np.empty(nv * 4, dtype=np.float32)
                    ca.data.foreach_get("color", cbuf)
                    colors_rgba = cbuf.reshape(nv, 4)
                    color_domain = "VERTEX"
                elif ca.domain == "CORNER" and len(ca.data) == len(me.loops):
                    cbuf = np.empty(len(me.loops) * 4, dtype=np.float32)
                    ca.data.foreach_get("color", cbuf)
                    colors_rgba = cbuf.reshape(-1, 4)[t_loops].reshape(nt, 12)
                    color_domain = "CORNER"

        face_mask = None
        if vertex_group_name and vertex_group_name in obj.vertex_groups:
            vg_idx = obj.vertex_groups[vertex_group_name].index
            v_in = np.zeros(nv, dtype=bool)
            for vi, v in enumerate(me.vertices):
                for g in v.groups:
                    if g.group == vg_idx and g.weight >= 0.5:
                        v_in[vi] = True
                        break
            if np.any(v_in):
                face_mask = np.all(v_in[tris], axis=1).astype(np.uint8)
                if not np.any(face_mask):
                    face_mask = np.any(v_in[tris], axis=1).astype(np.uint8)

        return {
            "verts": verts_f32,
            "tris": tris.astype(np.int32),
            "tri_uv": tri_uv,
            "normal_uv": normal_uv,
            "colors_rgba": colors_rgba,
            "color_domain": color_domain,
            "materials": materials,
            "tri_mat_slot": tri_mat_slot,
            "face_mask": face_mask,
            "origin_offset": off,
            "reflected": reflected,
        }
    finally:
        if mesh_tmp is not None and src_obj is not None:
            try:
                src_obj.to_mesh_clear()
            except Exception:
                pass


def _sample_catmull_rom(pts, cyclic=False, subdiv=4):
    n = len(pts)
    if n < 3:
        return pts
    ts = np.linspace(0.0, 1.0, subdiv + 1, dtype=np.float64)[1:]
    t2, t3 = ts * ts, ts * ts * ts
    out = [pts[0:1]]
    segs = n if cyclic else (n - 1)
    for i in range(segs):
        p0 = pts[(i - 1) % n] if cyclic else pts[max(0, i - 1)]
        p1, p2 = pts[i % n], pts[(i + 1) % n]
        p3 = pts[(i + 2) % n] if cyclic else pts[min(n - 1, i + 2)]
        seg = 0.5 * ((2.0 * p1) + (-p0 + p2) * ts[:, None] + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2[:, None] + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3[:, None])
        out.append(seg)
    return np.vstack(out)


def _sample_nurbs_cubic(pts, cyclic=False, subdiv=4, *, order=4, weights=None, endpoint=False):
    """Exact rational Cox-de Boor NURBS evaluation respecting order, weights, endpoint clamping & periodicity."""
    pts_a = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
    n = len(pts_a)
    if n < 2:
        return pts_a
    ord_i = max(2, min(int(order or 4), n))
    deg = ord_i - 1
    w = np.ones(n, dtype=np.float64) if weights is None else np.maximum(np.asarray(weights, dtype=np.float64).reshape(n), 1e-8)
    if cyclic:
        cpts = np.vstack([pts_a, pts_a[:deg]])
        cw = np.concatenate([w, w[:deg]])
        m = len(cpts)
        knots = np.arange(m + ord_i, dtype=np.float64)
        t0, t1 = float(knots[deg]), float(knots[m])
        n_steps = max(2, n * max(1, int(subdiv)))
    else:
        cpts, cw, m = pts_a, w, n
        if endpoint:
            inner = np.arange(1, m - deg, dtype=np.float64) if m > ord_i else np.empty(0, dtype=np.float64)
            end_v = float(max(1, m - deg))
            knots = np.concatenate([np.zeros(ord_i, dtype=np.float64), inner, np.full(ord_i, end_v, dtype=np.float64)])
            t0, t1 = 0.0, end_v
        else:
            knots = np.arange(m + ord_i, dtype=np.float64)
            t0, t1 = float(knots[deg]), float(knots[m])
        n_steps = max(2, max(1, m - 1) * max(1, int(subdiv)))
    ts = np.linspace(t0, t1, n_steps + 1, dtype=np.float64)
    out = np.empty((len(ts), 3), dtype=np.float64)
    for ti, u in enumerate(ts):
        if ti == len(ts) - 1:
            span = m - 1
            while span > deg and knots[span] >= t1:
                span -= 1
            u_eval = t1
        else:
            span = int(np.searchsorted(knots, u, side="right")) - 1
            span = max(deg, min(m - 1, span))
            u_eval = u
        d_p = np.array([cpts[span - deg + j] * cw[span - deg + j] for j in range(ord_i)], dtype=np.float64)
        d_w = np.array([cw[span - deg + j] for j in range(ord_i)], dtype=np.float64)
        for r in range(1, ord_i):
            for j in range(deg, r - 1, -1):
                ki = knots[span - deg + j]
                den = knots[span + 1 + j - r] - ki
                alpha = (u_eval - ki) / den if den > 1e-12 else 0.0
                d_p[j] = (1.0 - alpha) * d_p[j - 1] + alpha * d_p[j]
                d_w[j] = (1.0 - alpha) * d_w[j - 1] + alpha * d_w[j]
        out[ti] = d_p[deg] / max(float(d_w[deg]), 1e-12)
    return out


def extract_curves_for_anyhair(obj, *, depsgraph=None):
    """Extract evaluated world-space polylines, per-curve linear colors & lock IDs from Blender ``CURVES`` or ``CURVE``."""
    if obj is None or obj.type not in {"CURVES", "CURVE"} or obj.data is None:
        raise RefusalError("anyhair: expected a Blender CURVES or CURVE object", code="VALIDATION")
    dg = depsgraph
    if dg is None:
        try:
            dg = bpy.context.evaluated_depsgraph_get()
        except Exception:
            dg = None
    ev = obj.evaluated_get(dg) if dg is not None else obj
    mw = np.asarray(ev.matrix_world, dtype=np.float64)
    strands, colors, locks = [], None, None
    if obj.type == "CURVES":
        cd = ev.data
        n_c, n_p = len(cd.curves), len(cd.points)
        if n_c <= 0 or n_p <= 0:
            raise RefusalError(f"anyhair: CURVES object '{obj.name}' is empty", code="VALIDATION")
        pos = np.empty(n_p * 3, dtype=np.float32)
        cd.attributes["position"].data.foreach_get("vector", pos)
        pos_w = pos.reshape(n_p, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
        ct_attr, cy_attr = cd.attributes.get("curve_type"), cd.attributes.get("cyclic")
        no_attr, km_attr, nw_attr = cd.attributes.get("nurbs_order"), cd.attributes.get("knots_mode"), cd.attributes.get("nurbs_weight")
        c_types = c_cyclic = c_orders = c_kmodes = p_weights = None
        if ct_attr is not None and len(ct_attr.data) == n_c:
            c_types = np.empty(n_c, dtype=np.int8); ct_attr.data.foreach_get("value", c_types)
        if cy_attr is not None and len(cy_attr.data) == n_c:
            c_cyclic = np.empty(n_c, dtype=bool); cy_attr.data.foreach_get("value", c_cyclic)
        if no_attr is not None and len(no_attr.data) == n_c:
            c_orders = np.empty(n_c, dtype=np.int8); no_attr.data.foreach_get("value", c_orders)
        if km_attr is not None and len(km_attr.data) == n_c:
            c_kmodes = np.empty(n_c, dtype=np.int8); km_attr.data.foreach_get("value", c_kmodes)
        if nw_attr is not None and len(nw_attr.data) == n_p:
            p_weights = np.empty(n_p, dtype=np.float32); nw_attr.data.foreach_get("value", p_weights)
        for ci, c in enumerate(cd.curves):
            s = pos_w[c.first_point_index:c.first_point_index + c.points_length]
            ctype = int(c_types[ci]) if c_types is not None else 1
            cyc = bool(c_cyclic[ci]) if c_cyclic is not None else False
            if ctype == 2 and len(s) >= 2:  # CURVE_TYPE_BEZIER
                h_l, h_r = cd.attributes.get("handle_left"), cd.attributes.get("handle_right")
                if h_l is not None and h_r is not None:
                    i0, i1 = c.first_point_index, c.first_point_index + c.points_length
                    hl = np.array([h_l.data[k].vector for k in range(i0, i1)], dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
                    hr = np.array([h_r.data[k].vector for k in range(i0, i1)], dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
                    ts = np.linspace(0.0, 1.0, 5, dtype=np.float64)[1:]
                    omt = 1.0 - ts
                    pts_b = [s[0:1]]
                    nseg = len(s) if cyc else (len(s) - 1)
                    for j in range(nseg):
                        jn = (j + 1) % len(s)
                        seg = (omt[:, None] ** 3) * s[j] + (3 * omt[:, None] ** 2 * ts[:, None]) * hr[j] + (3 * omt[:, None] * ts[:, None] ** 2) * hl[jn] + (ts[:, None] ** 3) * s[jn]
                        pts_b.append(seg)
                    s = np.vstack(pts_b)
            elif ctype == 0 and len(s) >= 3:  # CURVE_TYPE_CATMULL_ROM
                s = _sample_catmull_rom(s, cyclic=cyc)
            elif ctype == 3 and len(s) >= 2:  # CURVE_TYPE_NURBS
                ord_i = int(c_orders[ci]) if c_orders is not None else 4
                endp = (int(c_kmodes[ci]) == 1) if c_kmodes is not None else False
                w_s = p_weights[c.first_point_index:c.first_point_index + c.points_length] if p_weights is not None else None
                s = _sample_nurbs_cubic(s, cyclic=cyc, order=ord_i, weights=w_s, endpoint=endp)
            elif cyc and len(s) >= 2:
                s = np.vstack([s, s[0:1]])
            strands.append(s)
        sc_a = cd.attributes.get("strand_color")
        gc_a = cd.attributes.get("groom_color")
        if sc_a is not None and sc_a.domain == "CURVE" and len(sc_a.data) == n_c:
            cb = np.empty(n_c * 4, dtype=np.float32)
            sc_a.data.foreach_get("color", cb)
            colors = cb.reshape(n_c, 4)
        elif gc_a is not None and gc_a.domain == "POINT" and len(gc_a.data) == n_p:
            cb = np.empty(n_p * 4, dtype=np.float32)
            gc_a.data.foreach_get("color", cb)
            pts_c = cb.reshape(n_p, 4)
            colors = np.stack([pts_c[c.first_point_index] for c in cd.curves], axis=0)
        la = cd.attributes.get("macro_lock_id")
        if la is not None and la.domain == "CURVE" and len(la.data) == n_c:
            lb = np.empty(n_c, dtype=np.int32)
            la.data.foreach_get("value", lb)
            locks = lb
    else:
        for sp in ev.data.splines:
            cyc = bool(getattr(sp, "use_cyclic_u", False))
            if sp.type == "BEZIER" and len(sp.bezier_points) >= 2:
                bps = sp.bezier_points
                ts = np.linspace(0.0, 1.0, 5, dtype=np.float64)[1:]
                omt = 1.0 - ts
                pts_b = [np.asarray(bps[0].co, dtype=np.float64)[None, :]]
                nseg = len(bps) if cyc else (len(bps) - 1)
                for j in range(nseg):
                    jn = (j + 1) % len(bps)
                    p0, h0, h1, p1 = np.asarray(bps[j].co), np.asarray(bps[j].handle_right), np.asarray(bps[jn].handle_left), np.asarray(bps[jn].co)
                    pts_b.append((omt[:, None] ** 3) * p0 + (3 * omt[:, None] ** 2 * ts[:, None]) * h0 + (3 * omt[:, None] * ts[:, None] ** 2) * h1 + (ts[:, None] ** 3) * p1)
                pts_l = np.vstack(pts_b)
            else:
                pts_l = np.array([[p.co.x, p.co.y, p.co.z] for p in sp.points], dtype=np.float64)
                if sp.type == "NURBS" and len(pts_l) >= 2:
                    w_l = np.array([float(getattr(p.co, "w", 1.0)) for p in sp.points], dtype=np.float64)
                    pts_l = _sample_nurbs_cubic(
                        pts_l, cyclic=cyc, order=int(getattr(sp, "order_u", 4)),
                        weights=w_l, endpoint=bool(getattr(sp, "use_endpoint_u", False)),
                    )
                elif cyc and len(pts_l) >= 2:
                    pts_l = np.vstack([pts_l, pts_l[0:1]])
            if len(pts_l) >= 2:
                strands.append(pts_l @ mw[:3, :3].T + mw[:3, 3][None, :])
    return strands, colors, locks


def extract_submesh_for_anyhair(verts, tris, *, origin_offset=None):
    """Wrap raw NumPy ``(verts, tris)`` (e.g. chroma-key isolated hair mesh) into AnyHair input dict."""
    v64 = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t32 = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    if origin_offset is not None:
        off = np.asarray(origin_offset, dtype=np.float64).reshape(3)
        vf32 = (v64 - off[None, :]).astype(np.float32)
    else:
        vf32, off = _rebase_origin(v64)
    return {
        "verts": vf32,
        "tris": t32,
        "tri_uv": None,
        "normal_uv": None,
        "colors_rgba": None,
        "color_domain": "NONE",
        "materials": [],
        "tri_mat_slot": None,
        "face_mask": None,
        "origin_offset": off,
        "reflected": False,
    }
