# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Existing-tree & foliage-mesh painterly restyling (exact barycentric normals + per-island pf_card, bpy)."""

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import brush_atlas, build_ops, lobe_math, shader_builder


def _detect_leaf_material_slots(obj, explicit_leaf_mat=None):
    """Identify foliage/leaf material slot indices; fail closed on multi-slot meshes with zero leaf candidates."""
    mats = list(obj.data.materials)
    if explicit_leaf_mat:
        hits = [i for i, m in enumerate(mats) if m is not None and m.name == explicit_leaf_mat]
        if not hits:
            names = [m.name for m in mats if m is not None]
            raise ValueError(f"leaf_material '{explicit_leaf_mat}' not found on '{obj.name}' (available: {names})")
        return hits
    if len(mats) <= 1:
        return [0]
    hits = []
    for idx, m in enumerate(mats):
        if m is None:
            continue
        lname = m.name.lower()
        has_alpha_or_leaf = any(k in lname for k in ("leaf", "leaves", "foliage", "canopy", "blossom", "petal", "needle", "frond"))
        if not has_alpha_or_leaf and m.use_nodes and m.node_tree is not None:
            for n in m.node_tree.nodes:
                if n.type == "BSDF_TRANSPARENT":
                    has_alpha_or_leaf = True
                    break
                if n.type == "BSDF_PRINCIPLED" and "Alpha" in n.inputs and n.inputs["Alpha"].is_linked:
                    has_alpha_or_leaf = True
                    break
        if has_alpha_or_leaf:
            hits.append(idx)
    if not hits:
        names = [m.name if m is not None else "<empty>" for m in mats]
        raise ValueError(
            f"Could not detect a leaf material slot on multi-material mesh '{obj.name}' (slots: {names}); "
            "pass leaf_material explicitly."
        )
    return hits


def _extract_source_alpha_rgba(mat):
    """If ``mat`` has an image texture with transparency, return its float32 RGBA array for 1:1 alpha preservation."""
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return None
    for n in mat.node_tree.nodes:
        if n.type == "TEX_IMAGE" and n.image is not None:
            arr = shader_builder.read_packed_image_rgba(n.image)
            if arr is not None and float(arr[:, :, 3].min()) < 0.95:
                return arr
    return None


def _fan_barycentric_normal(loc, face):
    """Interpolate smooth vertex normals across a triangle/quad/ngon using exact fan-triangle barycentric weights."""
    verts = list(face.verts)
    if len(verts) < 3:
        return face.normal.normalized() if face.normal.length > 1e-6 else Vector((0.0, 0.0, 1.0))
    v0 = verts[0]
    best_n = None
    best_err = float("inf")
    for i in range(1, len(verts) - 1):
        va, vb, vc = v0, verts[i], verts[i + 1]
        e0 = vb.co - va.co
        e1 = vc.co - va.co
        e2 = loc - va.co
        d00 = e0.dot(e0)
        d01 = e0.dot(e1)
        d11 = e1.dot(e1)
        denom = d00 * d11 - d01 * d01
        if abs(denom) < 1e-12:
            continue
        d20 = e2.dot(e0)
        d21 = e2.dot(e1)
        v = (d11 * d20 - d01 * d21) / denom
        w = (d00 * d21 - d01 * d20) / denom
        u = 1.0 - v - w
        err = max(0.0, -u) + max(0.0, -v) + max(0.0, -w)
        if err < best_err:
            cu, cv, cw = max(0.0, u), max(0.0, v), max(0.0, w)
            s = cu + cv + cw
            if s > 1e-8:
                cu, cv, cw = cu / s, cv / s, cw / s
            n_mix = va.normal * cu + vb.normal * cv + vc.normal * cw
            if n_mix.length > 1e-6:
                best_n = n_mix.normalized()
                best_err = err
                if err <= 1e-5:
                    return best_n
    if best_n is not None:
        return best_n
    return face.normal.normalized() if face.normal.length > 1e-6 else Vector((0.0, 0.0, 1.0))


def _bake_barycentric_normals_from_proxy(target_mesh, proxy_mesh, vertex_mask, normal_blend=0.88, proxy_to_target=None):
    """Transfer exact fan-triangle barycentric smooth normals from ``proxy_mesh`` onto masked vertices."""
    bm_p = bmesh.new()
    try:
        bm_p.from_mesh(proxy_mesh)
        if proxy_to_target is not None:
            bm_p.transform(proxy_to_target)
            if proxy_to_target.determinant() < 0.0:
                bmesh.ops.reverse_faces(bm_p, faces=bm_p.faces)
        bm_p.verts.ensure_lookup_table()
        bm_p.faces.ensure_lookup_table()
        bm_p.normal_update()
        bvh = BVHTree.FromBMesh(bm_p)

        n_v, n_l = len(target_mesh.vertices), len(target_mesh.loops)
        orig_cn = np.empty(n_l * 3, dtype=np.float32)
        target_mesh.corner_normals.foreach_get("vector", orig_cn)
        orig_cn = orig_cn.reshape(-1, 3)

        v_coords = np.empty(n_v * 3, dtype=np.float32)
        target_mesh.vertices.foreach_get("co", v_coords)
        v_coords = v_coords.reshape(-1, 3)

        proxy_n = np.zeros((n_v, 3), dtype=np.float32)
        for vi in np.nonzero(vertex_mask)[0]:
            loc, face_n, f_idx, _dist = bvh.find_nearest(Vector(v_coords[int(vi)]))
            if loc is None or f_idx is None or f_idx < 0 or f_idx >= len(bm_p.faces):
                proxy_n[vi] = (0.0, 0.0, 1.0)
                continue
            n_vec = _fan_barycentric_normal(loc, bm_p.faces[f_idx])
            if n_vec.length <= 1e-6 and face_n is not None and face_n.length > 1e-6:
                n_vec = face_n.normalized()
            proxy_n[vi] = (n_vec.x, n_vec.y, n_vec.z)
    finally:
        bm_p.free()

    loop_v = np.empty(n_l, dtype=np.int32)
    target_mesh.loops.foreach_get("vertex_index", loop_v)
    blend = max(0.0, min(1.0, float(normal_blend)))
    mask_l = vertex_mask[loop_v]
    blended = orig_cn.copy()
    if mask_l.any():
        pn_l = proxy_n[loop_v[mask_l]]
        mix = orig_cn[mask_l] * (1.0 - blend) + pn_l * blend
        mix /= np.maximum(np.linalg.norm(mix, axis=1, keepdims=True), 1e-6)
        blended[mask_l] = mix

    target_mesh.polygons.foreach_set("use_smooth", [True] * len(target_mesh.polygons))
    target_mesh.normals_split_custom_set(np.ascontiguousarray(blended, dtype=np.float32))
    return int(vertex_mask.sum())


def _assign_per_island_pf_card(mesh, leaf_slot_set, v_coords, seed):
    """Assign ONE constant ``pf_card`` (tile_id, hue_j, val_j, sky_ao) per connected leaf island on CORNER domain."""
    n_v, n_l, n_p = len(mesh.vertices), len(mesh.loops), len(mesh.polygons)
    parent = list(range(n_v))

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a, b):
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    leaf_polys = []
    for poly in mesh.polygons:
        if poly.material_index in leaf_slot_set and len(poly.vertices) > 0:
            leaf_polys.append(poly)
            v0 = int(poly.vertices[0])
            for vi in poly.vertices[1:]:
                _union(v0, int(vi))

    # Collect per-island Z range for subtle canopy vertical AO.
    z_all = v_coords[:, 2]
    z_lo = float(z_all.min()) if len(z_all) else 0.0
    z_span = max(float(z_all.max() - z_lo) if len(z_all) else 1.0, 1e-4)

    island_z = {}
    for poly in leaf_polys:
        r = _find(int(poly.vertices[0]))
        zc = float(v_coords[list(poly.vertices), 2].mean())
        acc = island_z.get(r)
        if acc is None:
            island_z[r] = [zc, 1]
        else:
            acc[0] += zc
            acc[1] += 1

    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    island_rgba = {}
    for r in sorted(island_z.keys()):
        z_avg = island_z[r][0] / max(island_z[r][1], 1)
        sky_ao = max(0.25, min(1.0, 0.32 + 0.68 * ((z_avg - z_lo) / z_span)))
        island_rgba[r] = (
            float(rng.uniform(0.0, 1.0)),
            float(rng.uniform(0.0, 1.0)),
            float(rng.uniform(0.0, 1.0)),
            float(sky_ao),
        )

    corner_col = np.full((n_l, 4), (0.1, 0.5, 0.5, 1.0), dtype=np.float32)
    for poly in leaf_polys:
        rgba = island_rgba[_find(int(poly.vertices[0]))]
        s0, s1 = poly.loop_start, poly.loop_start + poly.loop_total
        corner_col[s0:s1] = rgba

    old_attr = mesh.attributes.get("pf_card")
    if old_attr is not None:
        mesh.attributes.remove(old_attr)
    c_attr = mesh.attributes.new(name="pf_card", type="FLOAT_COLOR", domain="CORNER")
    c_attr.data.foreach_set("color", corner_col.reshape(-1))
    return len(island_rgba)


def restyle_existing_mesh(
    context,
    source_obj,
    *,
    normal_source="LOBES",
    proxy_obj=None,
    leaf_material_name=None,
    brush_style=None,
    custom_alpha_rgba=None,
    atlas_resolution=1024,
    seed=7,
    ramp,
    normal_blend=0.88,
    hue_jitter=0.04,
    value_jitter=0.09,
    rim_strength=0.38,
    shadow_source="CARDS",
    shadow_density=0.65,
    in_place=False,
):
    """Restyle any existing tree/foliage mesh with smooth barycentric canopy normals + per-island Painterly NPR shader."""
    nsrc = str(normal_source or "LOBES").upper()
    if nsrc == "PROXY" and (proxy_obj is None or proxy_obj.type != "MESH" or proxy_obj.data is None):
        raise ValueError("RESTYLE_MESH with normal_source='PROXY' requires a non-empty mesh proxy_object")

    coll = build_ops.editable_collection_for(context, source_obj)
    has_gn = any(m.type == "NODES" for m in source_obj.modifiers)
    if in_place and has_gn:
        raise ValueError("RESTYLE_MESH cannot run in_place=True on an object with Geometry Nodes modifiers; pass in_place=False")

    orig_materials = None
    had_custom_normals = False
    created_work = False
    if in_place:
        work_obj = source_obj
        orig_materials = [m.name if m is not None else None for m in work_obj.data.materials]
        had_custom_normals = bool(work_obj.data.has_custom_normals)
        if work_obj.data.users > 1:
            work_obj.data = work_obj.data.copy()
    else:
        tmp_eval_obj = tmp_nt = None
        try:
            eval_source = source_obj
            if has_gn:
                tmp_eval_obj = source_obj.copy()
                coll.objects.link(tmp_eval_obj)
                tmp_nt = bpy.data.node_groups.new("__pf_tmp_realize", "GeometryNodeTree")
                tmp_nt.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
                tmp_nt.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
                gi = tmp_nt.nodes.new("NodeGroupInput")
                go = tmp_nt.nodes.new("NodeGroupOutput")
                rl = tmp_nt.nodes.new("GeometryNodeRealizeInstances")
                tmp_nt.links.new(gi.outputs["Geometry"], rl.inputs["Geometry"])
                tmp_nt.links.new(rl.outputs["Geometry"], go.inputs["Geometry"])
                tmp_realize = tmp_eval_obj.modifiers.new("__pf_tmp_realize", "NODES")
                tmp_realize.node_group = tmp_nt
                eval_source = tmp_eval_obj
            dg = build_ops.get_depsgraph(context)
            dg.update()
            new_mesh = bpy.data.meshes.new_from_object(eval_source.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
        finally:
            if tmp_eval_obj is not None:
                bpy.data.objects.remove(tmp_eval_obj, do_unlink=True)
            if tmp_nt is not None and tmp_nt.users == 0:
                bpy.data.node_groups.remove(tmp_nt)
        if len(new_mesh.vertices) == 0 or len(new_mesh.polygons) == 0:
            bpy.data.meshes.remove(new_mesh)
            raise ValueError(f"Source mesh '{source_obj.name}' produced empty geometry")
        new_mesh.name = f"{source_obj.name}_PainterlyMesh"
        work_obj = bpy.data.objects.new(f"{source_obj.name}_Painterly", new_mesh)
        work_obj.matrix_world = source_obj.matrix_world.copy()
        coll.objects.link(work_obj)
        created_work = True

    def _cleanup_created():
        if created_work and work_obj.name in bpy.data.objects:
            wm = work_obj.data if isinstance(work_obj.data, bpy.types.Mesh) else None
            bpy.data.objects.remove(work_obj, do_unlink=True)
            if wm is not None and wm.users == 0:
                bpy.data.meshes.remove(wm)

    mesh = work_obj.data
    if len(mesh.vertices) == 0 or len(mesh.polygons) == 0:
        _cleanup_created()
        raise ValueError(f"Source mesh '{source_obj.name}' has no vertices or polygons to restyle")
    if len(mesh.uv_layers) == 0:
        _cleanup_created()
        raise ValueError(
            f"Mesh '{source_obj.name}' has no UV map for cutout leaf cards; unwrap leaf UVs first or use DRESS_PROXY."
        )
    uv_map_name = mesh.uv_layers.active.name if mesh.uv_layers.active is not None else mesh.uv_layers[0].name

    try:
        leaf_slots = _detect_leaf_material_slots(work_obj, explicit_leaf_mat=leaf_material_name)
    except ValueError:
        _cleanup_created()
        raise
    leaf_slot_set = set(leaf_slots)

    n_v = len(mesh.vertices)
    leaf_v_mask = np.zeros((n_v,), dtype=bool)
    for poly in mesh.polygons:
        if poly.material_index in leaf_slot_set:
            for vi in poly.vertices:
                leaf_v_mask[vi] = True
    if not leaf_v_mask.any():
        leaf_v_mask[:] = True

    v_coords = np.empty(n_v * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", v_coords)
    v_coords = v_coords.reshape(-1, 3)
    leaf_pts = v_coords[leaf_v_mask]

    temp_proxy_mesh = None
    proxy_to_target = None
    if nsrc == "PROXY":
        dg = build_ops.get_depsgraph(context)
        dg.update()
        temp_proxy_mesh = bpy.data.meshes.new_from_object(proxy_obj.evaluated_get(dg), preserve_all_data_layers=False, depsgraph=dg)
        if len(temp_proxy_mesh.polygons) == 0:
            bpy.data.meshes.remove(temp_proxy_mesh)
            _cleanup_created()
            raise ValueError(f"Evaluated proxy_object '{proxy_obj.name}' has no polygons")
        proxy_mesh = temp_proxy_mesh
        proxy_to_target = work_obj.matrix_world.inverted_safe() @ proxy_obj.matrix_world
    elif nsrc == "HULL":
        if len(leaf_pts) < 4:
            _cleanup_created()
            raise ValueError("RESTYLE_MESH with normal_source='HULL' requires at least 4 leaf vertices")
        bm_h = bmesh.new()
        try:
            for pt in leaf_pts[::max(1, len(leaf_pts) // 2000)]:
                bm_h.verts.new(tuple(float(c) for c in pt))
            bmesh.ops.convex_hull(bm_h, input=bm_h.verts)
            if len(bm_h.faces) == 0:
                _cleanup_created()
                raise ValueError("RESTYLE_MESH HULL proxy is degenerate (coplanar vertices); use normal_source='LOBES'")
            bmesh.ops.recalc_face_normals(bm_h, faces=bm_h.faces)
            temp_proxy_mesh = bpy.data.meshes.new("__pf_hull_proxy")
            bm_h.to_mesh(temp_proxy_mesh)
        finally:
            bm_h.free()
        temp_proxy_mesh.polygons.foreach_set("use_smooth", [True] * len(temp_proxy_mesh.polygons))
        proxy_mesh = temp_proxy_mesh
    else:
        lobes = lobe_math.fit_canopy_lobes_from_points(leaf_pts, k=5, seed=seed)
        temp_proxy_mesh = build_ops.build_metaball_proxy_mesh(context, lobes, "__pf_restyle_lobes")
        proxy_mesh = temp_proxy_mesh

    try:
        updated_verts = _bake_barycentric_normals_from_proxy(
            mesh, proxy_mesh, leaf_v_mask, normal_blend=normal_blend, proxy_to_target=proxy_to_target,
        )
    except Exception:
        _cleanup_created()
        raise
    finally:
        if temp_proxy_mesh is not None and temp_proxy_mesh.users == 0:
            bpy.data.meshes.remove(temp_proxy_mesh)

    warnings = []
    src_mat = mesh.materials[leaf_slots[0]] if leaf_slots and leaf_slots[0] < len(mesh.materials) else None
    src_alpha_arr = custom_alpha_rgba if custom_alpha_rgba is not None else _extract_source_alpha_rgba(src_mat)
    req_style = str(brush_style).upper() if brush_style else None
    if (req_style is None or req_style == "CUSTOM") and src_alpha_arr is not None:
        # Preserve source leaf silhouette 1:1 (tile_2x2=False) when reused from source material; tile 2x2 when custom PNG supplied.
        is_explicit_custom_file = custom_alpha_rgba is not None
        atlas_arr, atlas_sha = brush_atlas.generate_brush_atlas(
            "CUSTOM", resolution=atlas_resolution, seed=seed, custom_rgba=src_alpha_arr, tile_2x2=is_explicit_custom_file,
        )
        eff_style = "CUSTOM"
        use_tiled = is_explicit_custom_file
    else:
        if req_style == "CUSTOM":
            warnings.append("custom_alpha_missing_fell_back_to_gouache")
        eff_style = req_style if (req_style and req_style != "CUSTOM") else "GOUACHE_CLUSTER"
        atlas_arr, atlas_sha = brush_atlas.generate_brush_atlas(eff_style, resolution=atlas_resolution, seed=seed)
        use_tiled = True

    island_count = _assign_per_island_pf_card(mesh, leaf_slot_set, v_coords, seed)

    atlas_img = shader_builder.pack_float_rgba_image(f"{work_obj.name}_BrushAtlas", atlas_arr, is_data=True)
    leaf_mat = shader_builder.build_painterly_foliage_material(
        f"{work_obj.name}_PFLeafMat", atlas_img, ramp,
        live_mode="REALIZED",
        shadow_source=shadow_source,
        hue_jitter=hue_jitter,
        value_jitter=value_jitter,
        rim_strength=rim_strength,
        shadow_density=shadow_density,
        use_tiled_uv=use_tiled,
        uv_map=uv_map_name,
    )
    if not len(mesh.materials):
        mesh.materials.append(leaf_mat)
    else:
        for slot_idx in leaf_slots:
            if slot_idx < len(mesh.materials):
                mesh.materials[slot_idx] = leaf_mat

    vl = getattr(context, "view_layer", None)
    if vl is not None:
        try:
            for o in vl.objects:
                o.select_set(False)
            work_obj.select_set(True)
            vl.objects.active = work_obj
        except Exception:
            pass

    return {
        "object": work_obj,
        "updated_vertices": updated_verts,
        "leaf_islands": island_count,
        "leaf_slots": leaf_slots,
        "uv_map": uv_map_name,
        "normal_source": nsrc,
        "brush_style": eff_style,
        "atlas_sha": atlas_sha,
        "atlas_image": atlas_img.name,
        "leaf_material": leaf_mat.name,
        "orig_materials": orig_materials,
        "had_custom_normals": had_custom_normals,
        "warnings": warnings,
    }
