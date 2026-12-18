# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Silhouette-Aware Auto-LOD Chain, Octahedral Impostor Baker & CoACD-style Physics Collision Hull Generator."""

import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .pbr_bake_maps import save_image_data
from .v300_path_guard import require_write_path, safe_filename


def _octa_decode_hemi(u, v):
    """Map [0,1]^2 to upper-hemisphere unit direction via octahedral mapping."""
    x = u * 2.0 - 1.0
    y = v * 2.0 - 1.0
    t_x = 0.5 * (x + y)
    t_y = 0.5 * (x - y)
    z = max(0.0, 1.0 - abs(t_x) - abs(t_y))
    vec = Vector((t_x, t_y, z))
    return vec.normalized() if vec.length > 1e-6 else Vector((0.0, 0.0, 1.0))


def _bake_octahedral_impostor(obj, grid_n=6, res=256, out_dir=None, context=None):
    """Raycast orthographic octahedral-hemisphere Albedo, Normal & Depth impostor atlases + 2-tri quad."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.transform(bm, matrix=obj.matrix_world, verts=bm.verts)
    bm.normal_update()
    bvh = BVHTree.FromBMesh(bm)
    corners = [v.co for v in bm.verts]
    bm.free()
    if not corners:
        return None
    mn = Vector((min(v.x for v in corners), min(v.y for v in corners), min(v.z for v in corners)))
    mx = Vector((max(v.x for v in corners), max(v.y for v in corners), max(v.z for v in corners)))
    ctr = (mn + mx) * 0.5
    rad = max(0.1, (mx - mn).length * 0.55)

    g = max(2, min(12, int(grid_n)))
    tile = max(16, int(res) // g)
    atlas_s = tile * g
    alb = np.zeros((atlas_s, atlas_s, 4), dtype=np.float32)
    nrm = np.full((atlas_s, atlas_s, 4), (0.5, 0.5, 1.0, 0.0), dtype=np.float32)
    dep = np.zeros((atlas_s, atlas_s, 4), dtype=np.float32)

    base_col = (0.72, 0.74, 0.78)
    if obj.active_material and obj.active_material.node_tree:
        bsdf = next((n for n in obj.active_material.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf and "Base Color" in bsdf.inputs:
            c = bsdf.inputs["Base Color"].default_value
            base_col = (float(c[0]), float(c[1]), float(c[2]))

    hits = 0
    for gy in range(g):
        for gx in range(g):
            view_d = _octa_decode_hemi((gx + 0.5) / float(g), (gy + 0.5) / float(g))
            up_ref = Vector((0.0, 0.0, 1.0)) if abs(view_d.z) < 0.95 else Vector((0.0, 1.0, 0.0))
            right = up_ref.cross(view_d).normalized()
            up = view_d.cross(right).normalized()
            for ty in range(tile):
                sv = ((ty + 0.5) / float(tile) * 2.0 - 1.0) * rad
                for tx in range(tile):
                    su = ((tx + 0.5) / float(tile) * 2.0 - 1.0) * rad
                    orig = ctr + view_d * (rad * 2.2) + right * su + up * sv
                    loc, hn, _fi, dist = bvh.ray_cast(orig, -view_d, rad * 4.5)
                    if loc is not None:
                        hits += 1
                        px, py = gx * tile + tx, gy * tile + ty
                        nh = hn.normalized()
                        ndotl = max(0.22, nh.dot(view_d))
                        alb[py, px] = (base_col[0] * ndotl, base_col[1] * ndotl, base_col[2] * ndotl, 1.0)
                        nrm[py, px] = (0.5 * nh.x + 0.5, 0.5 * nh.y + 0.5, 0.5 * nh.z + 0.5, 1.0)
                        dv = max(0.0, min(1.0, 1.0 - dist / (rad * 4.4)))
                        dep[py, px] = (dv, dv, dv, 1.0)

    from .scene_checkpoint_ops import _canonical_obj_name
    base_nm = safe_filename(_canonical_obj_name(obj.name), fallback="impostor", max_len=32)
    raw_arrs = {"ALBEDO": alb, "NORMAL": nrm, "DEPTH": dep}
    imgs = {
        "ALBEDO": save_image_data(f"{base_nm}_Impostor_Albedo", alb, non_color=False, context=context),
        "NORMAL": save_image_data(f"{base_nm}_Impostor_Normal", nrm, non_color=True, context=context),
        "DEPTH": save_image_data(f"{base_nm}_Impostor_Depth", dep, non_color=True, context=context),
    }
    saved = []
    if out_dir:
        od = require_write_path(out_dir)
        staged = context is not None and hasattr(context, "track_id") and hasattr(context, "extras")
        if not staged:
            od.mkdir(parents=True, exist_ok=True)
        for k, im in imgs.items():
            fp = require_write_path(od / f"{base_nm}_impostor_{k.lower()}.png")
            if staged:
                context.extras.setdefault("v300_image_saves", []).append((im.name, str(fp), raw_arrs[k].copy()))
            else:
                im.filepath_raw = str(fp)
                im.file_format = "PNG"
                im.save()
            saved.append(str(fp))
    return {"atlas_size": atlas_s, "grid": g, "hits": hits, "images": {k: v.name for k, v in imgs.items()}, "files": saved}


def apply_game_lod_impostor(context, obj, operation):
    """Generate Silhouette/UV-Preserving LOD1..LODk meshes and optional Octahedral Impostor Atlas."""
    from .scene_checkpoint_ops import _canonical_obj_name
    _mesh(context, obj)
    p = operation["parameters"]
    base_nm = _canonical_obj_name(obj.name)
    base_tris = sum(max(1, len(poly.vertices) - 2) for poly in obj.data.polygons)
    created_lods = []

    for idx, ratio in enumerate(p["lod_ratios"], start=1):
        lod_me = obj.data.copy()
        lod_me.name = f"{base_nm}_LOD{idx}_Mesh"
        lod_ob = bpy.data.objects.new(f"{base_nm}_LOD{idx}", lod_me)
        lod_ob.matrix_world = obj.matrix_world.copy()
        if hasattr(context, "track_id"):
            context.track_id(lod_me)
            context.track_id(lod_ob)
        if hasattr(context, "add_object"):
            context.add_object(lod_ob, f"{base_nm}_LOD{idx}")
        else:
            context.scene.collection.objects.link(lod_ob)
        md = lod_ob.modifiers.new("Angelo_AutoLOD", "DECIMATE")
        md.decimate_type = "COLLAPSE"
        md.ratio = max(0.02, min(0.95, float(ratio)))
        if p.get("protect_uv_seams", True):
            md.delimit = {"UV", "SHARP", "MATERIAL"}
        deps = context.view_layer.depsgraph if hasattr(context, "view_layer") else bpy.context.evaluated_depsgraph_get()
        deps.update()
        ev = lod_ob.evaluated_get(deps)
        em = ev.to_mesh()
        bm = bmesh.new()
        bm.from_mesh(em)
        bm.to_mesh(lod_me)
        bm.free()
        ev.to_mesh_clear()
        lod_ob.modifiers.remove(md)
        lod_tris = sum(max(1, len(poly.vertices) - 2) for poly in lod_me.polygons)
        created_lods.append({"lod": idx, "object": lod_ob.name, "ratio": float(ratio), "triangles": lod_tris})

    impostor = None
    if p.get("bake_octahedral_impostor"):
        impostor = _bake_octahedral_impostor(
            obj, grid_n=int(p["impostor_grid"]), res=int(p["impostor_resolution"]),
            out_dir=p.get("output_dir"), context=context,
        )
    _update_stage(context)
    return _readback(obj, operation, game_lod_impostor={
        "base_triangles": base_tris, "lods": created_lods, "impostor": impostor,
    })


def _bm_volume_and_hull_volume(bm):
    vol = abs(float(bm.calc_volume(signed=True)))
    hbm = bmesh.new()
    for v in bm.verts:
        hbm.verts.new(v.co)
    if len(hbm.verts) >= 4:
        res = bmesh.ops.convex_hull(hbm, input=list(hbm.verts))
        keep = set(res.get("geom", ()))
        for v in list(hbm.verts):
            if v not in keep:
                hbm.verts.remove(v)
        bmesh.ops.recalc_face_normals(hbm, faces=list(hbm.faces))
        hvol = abs(float(hbm.calc_volume(signed=True)))
    else:
        hvol = vol
    hbm.free()
    return vol, max(hvol, vol, 1e-9)


def _bisect_concave_part(part, plane_co, plane_no):
    """Split a concave BMesh cleanly along a plane while preserving each side's true concave surface."""
    children = []
    p_co, p_no = Vector(plane_co), Vector(plane_no).normalized()
    for clear_out in (True, False):
        sbm = part.copy()
        geom = list(sbm.verts) + list(sbm.edges) + list(sbm.faces)
        res = bmesh.ops.bisect_plane(
            sbm, geom=geom, dist=1e-5, plane_co=p_co, plane_no=p_no,
            clear_outer=clear_out, clear_inner=not clear_out,
        )
        cut_edges = [g for g in res.get("geom_cut", ()) if isinstance(g, bmesh.types.BMEdge)]
        if cut_edges:
            try:
                bmesh.ops.contextual_create(sbm, geom=cut_edges)
            except Exception:
                pass
        bmesh.ops.recalc_face_normals(sbm, faces=list(sbm.faces))
        if len(sbm.verts) >= 4 and len(sbm.faces) >= 4:
            children.append(sbm)
        else:
            sbm.free()
    return children


def _hull_prefix(naming, mode):
    if naming == "UNREAL_UCX":
        return {"FIT_BOX": "UBX", "FIT_SPHERE": "USP", "FIT_CAPSULE": "UCP"}.get(mode, "UCX")
    if naming == "GODOT_COLONLY":
        return "COL"
    return "Collider"


def _hull_name(base_nm, naming, mode, idx):
    if naming == "UNREAL_UCX":
        return f"{_hull_prefix(naming, mode)}_{base_nm}_{idx:02d}"
    if naming == "GODOT_COLONLY":
        return f"{base_nm}_{idx:02d}-colonly"
    return f"{base_nm}_Collider_{idx:02d}"


def _build_convex_hull_mesh(pts, name):
    bm = bmesh.new()
    for pt in pts:
        bm.verts.new(pt)
    if len(bm.verts) >= 4:
        res = bmesh.ops.convex_hull(bm, input=list(bm.verts))
        geom_in = set(res.get("geom", ()))
        for v in list(bm.verts):
            if v not in geom_in:
                bm.verts.remove(v)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()
    me.update()
    return me


def apply_game_collision_hulls(context, obj, operation):
    """Generate physics collision hulls (recursive CoACD-style convex decomposition or tight Box/Sphere/Capsule)."""
    from .scene_checkpoint_ops import _canonical_obj_name
    _mesh(context, obj)
    p = operation["parameters"]
    mode = p["mode"]
    naming = p["naming_convention"]
    base_nm = _canonical_obj_name(obj.name)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    pts_all = np.array([(v.co.x, v.co.y, v.co.z) for v in bm.verts], dtype=np.float64)
    if len(pts_all) < 4:
        bm.free()
        return _readback(obj, operation, game_collision_hulls={"hulls": []})

    mn = pts_all.min(axis=0)
    mx = pts_all.max(axis=0)
    ext = mx - mn
    ctr = 0.5 * (mn + mx)

    if mode == "AUTO_BEST":
        v_mesh, v_hull = _bm_volume_and_hull_volume(bm)
        box_vol = max(1e-9, float(np.prod(np.maximum(1e-4, ext))))
        mode = "FIT_BOX" if (v_mesh / box_vol) > 0.88 else "CONVEX_DECOMPOSITION"

    hull_meshes = []
    if mode == "FIT_BOX":
        hb = bmesh.new()
        bmesh.ops.create_cube(hb, size=1.0)
        for v in hb.verts:
            v.co = Vector((ctr[0] + v.co.x * ext[0], ctr[1] + v.co.y * ext[1], ctr[2] + v.co.z * ext[2]))
        me = bpy.data.meshes.new(f"{_hull_name(base_nm, naming, mode, 0)}_Mesh")
        hb.to_mesh(me)
        hb.free()
        hull_meshes.append((_hull_name(base_nm, naming, mode, 0), me))
    elif mode == "FIT_SPHERE":
        rad = float(np.linalg.norm(pts_all - ctr[None, :], axis=1).max())
        hb = bmesh.new()
        bmesh.ops.create_icosphere(hb, subdivisions=2, radius=max(1e-3, rad))
        for v in hb.verts:
            v.co += Vector(ctr)
        me = bpy.data.meshes.new(f"{_hull_name(base_nm, naming, mode, 0)}_Mesh")
        hb.to_mesh(me)
        hb.free()
        hull_meshes.append((_hull_name(base_nm, naming, mode, 0), me))
    elif mode == "FIT_CAPSULE":
        r_xy = np.linalg.norm(pts_all[:, :2] - ctr[None, :2], axis=1)
        rad = max(1e-3, float(r_xy.max()))
        cap_z = np.sqrt(np.maximum(0.0, rad * rad - r_xy * r_xy))
        half_h = max(0.0, float((np.abs(pts_all[:, 2] - ctr[2]) - cap_z).max()))
        hb = bmesh.new()
        bmesh.ops.create_uvsphere(hb, u_segments=16, v_segments=11, radius=rad)
        for v in hb.verts:
            v.co.z += half_h if v.co.z > 0.0 else -half_h
            v.co += Vector(ctr)
        me = bpy.data.meshes.new(f"{_hull_name(base_nm, naming, mode, 0)}_Mesh")
        hb.to_mesh(me)
        hb.free()
        hull_meshes.append((_hull_name(base_nm, naming, mode, 0), me))
    else:
        # Recursive CoACD-style concavity-guided PCA plane bisection on true concave geometry
        max_h = max(1, min(32, int(p["max_hulls"])))
        conc_thr = float(p["concavity_threshold"])
        parts = [bm.copy()]
        unsplit = set()
        while len(parts) < max_h:
            best_i, best_conc = -1, 0.0
            for i, part in enumerate(parts):
                if i in unsplit or len(part.verts) < 6:
                    continue
                vm, vh = _bm_volume_and_hull_volume(part)
                conc = max(0.0, 1.0 - vm / vh)
                if conc > best_conc:
                    best_conc, best_i = conc, i
            if best_i < 0 or best_conc <= conc_thr:
                break
            part = parts[best_i]
            p_arr = np.array([(v.co.x, v.co.y, v.co.z) for v in part.verts], dtype=np.float64)
            p_ctr = p_arr.mean(axis=0)
            _u, _s, vt = np.linalg.svd(p_arr - p_ctr, full_matrices=False)
            children = []
            for ax in vt:
                if float(np.linalg.norm(ax)) < 1e-6:
                    continue
                cand = _bisect_concave_part(part, p_ctr, ax)
                if len(cand) == 2:
                    children = cand
                    break
                for c in cand:
                    c.free()
            if len(children) == 2:
                parts.pop(best_i).free()
                unsplit = {u - 1 if u > best_i else u for u in unsplit if u != best_i}
                parts.extend(children)
            else:
                unsplit.add(best_i)

        for idx, part in enumerate(parts):
            nm = _hull_name(base_nm, naming, mode, idx)
            me = _build_convex_hull_mesh([tuple(v.co) for v in part.verts], nm)
            part.free()
            hull_meshes.append((nm, me))
    bm.free()

    created = []
    for hname, hme in hull_meshes:
        ho = bpy.data.objects.new(hname, hme)
        ho.matrix_world = obj.matrix_world.copy()
        ho.display_type = "WIRE"
        if hasattr(context, "track_id"):
            context.track_id(hme)
            context.track_id(ho)
        if hasattr(context, "add_object"):
            context.add_object(ho, hname)
        else:
            context.scene.collection.objects.link(ho)
        created.append({"object": ho.name, "verts": len(hme.vertices), "faces": len(hme.polygons)})

    _update_stage(context)
    return _readback(obj, operation, game_collision_hulls={
        "mode": mode, "naming": naming, "hull_count": len(created), "hulls": created,
    })
