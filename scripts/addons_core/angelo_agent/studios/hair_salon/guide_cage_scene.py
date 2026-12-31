# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 scene, evaluated HeadFrame/BVH, ownership & helper builders for Hair Guide Cage."""

import json

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from ...anime_char_common import LANDMARK_PROP
from . import compiler as hsc
from . import guide_cage_spec as gcs
from .guide_cage_tx import (  # noqa: F401
    CAGE_UID_PROP,
    COL_OWNER_UID_PROP,
    DEL_PROP,
    OWNER_UID_PROP,
    _purge_orphan_data,
    assert_commit_write_authority,
    assert_no_shared_collection_mutation,
    commit_staged_swap,
    ensure_cage_collection,
    ensure_root_uid,
    finalize_staged_swap,
    is_collection_shared_with_other_scene,
    is_in_scene,
    is_linked_in_other_scene,
    is_owned_child,
    logical_commit_name,
    logical_root_name,
    obj_uid,
    owned_children_in_scene,
    remove_objects_and_orphan_data,
    resolve_live_or_staged_obj,
    rollback_staged_build,
    scene_collections_set,
)


def _orthonormal_basis_from_matrix(mw):
    rot3 = mw.to_3x3()
    r, f, u = (np.array(tuple(rot3 @ Vector(v)), dtype=np.float64) for v in ((1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)))
    rn = float(np.linalg.norm(r))
    r = r / rn if rn > 1e-8 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    u = u - float(np.dot(u, r)) * r
    un = float(np.linalg.norm(u))
    u = u / un if un > 1e-8 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
    f = f - float(np.dot(f, r)) * r - float(np.dot(f, u)) * u
    fn = float(np.linalg.norm(f))
    f = (f / fn) if fn > 1e-8 else np.cross(u, r) / max(float(np.linalg.norm(np.cross(u, r))), 1e-8)
    return r, f, u


def head_frame_and_bvh_from_obj(head_obj, depsgraph=None):
    """Extract evaluated anatomical ``HeadFrame`` (rotation/pose/shape-keys) and world ``BVHTree``."""
    if head_obj is None or head_obj.type != "MESH" or head_obj.data is None:
        return hsc.default_head_frame(), None

    deps = depsgraph
    if deps is None and getattr(bpy, "context", None) is not None:
        deps = bpy.context.evaluated_depsgraph_get()
    ev = head_obj.evaluated_get(deps) if deps is not None else head_obj
    mw = ev.matrix_world.copy()
    mesh_ev = ev.to_mesh() if deps is not None else head_obj.data
    bvh = None
    try:
        if not mesh_ev.vertices:
            return hsc.default_head_frame(), None
        mesh_ev.calc_loop_triangles()
        v_w_list = [mw @ v.co for v in mesh_ev.vertices]
        pts_w = np.array([(v.x, v.y, v.z) for v in v_w_list], dtype=np.float64)
        tris = [tuple(t.vertices) for t in mesh_ev.loop_triangles]
        if v_w_list and tris:
            bvh = BVHTree.FromPolygons(v_w_list, tris, all_triangles=True)
    finally:
        if deps is not None:
            ev.to_mesh_clear()

    r_ax, f_ax, u_ax = _orthonormal_basis_from_matrix(mw)
    origin_w = np.array([mw.translation.x, mw.translation.y, mw.translation.z], dtype=np.float64)
    rel_w = pts_w - origin_w[None, :]
    pts_loc = np.column_stack([rel_w @ r_ax, rel_w @ f_ax, rel_w @ u_ax])
    lo, hi = pts_loc.min(axis=0), pts_loc.max(axis=0)
    size = np.maximum(hi - lo, 0.05)

    raw_lm, lm = head_obj.get(LANDMARK_PROP), None
    if isinstance(raw_lm, str):
        try:
            lm = json.loads(raw_lm)
        except Exception:
            lm = None
    elif isinstance(raw_lm, dict):
        lm = raw_lm

    if isinstance(lm, dict) and lm.get("head_center") and lm.get("head_radii"):
        hc = mw @ Vector(lm["head_center"])
        scale_v = mw.to_scale()
        hr = [max(0.03, abs(float(lm["head_radii"][i]) * float(scale_v[i]))) for i in range(3)]
        ctr_w = np.array([hc.x, hc.y, hc.z], dtype=np.float64)
        rad = np.array(hr, dtype=np.float64)
        # Reconcile static landmarks against live evaluated deformation (e.g. shape keys / modifiers)
        rel_c = pts_w - ctr_w[None, :]
        loc_c = np.column_stack([rel_c @ r_ax, rel_c @ f_ax, rel_c @ u_ax])
        head_band = loc_c[loc_c[:, 2] >= -1.25 * rad[2]]
        if len(head_band) >= 12:
            elo, ehi = head_band.min(axis=0), head_band.max(axis=0)
            er = 0.5 * (ehi - elo)
            # Only expand when evaluated mesh noticeably grew beyond stored static landmarks (> 2%)
            if np.any(er > rad * 1.02):
                rad = np.maximum(rad, er * np.array([0.98, 0.98, 0.95], dtype=np.float64))
                c_shift = 0.5 * (elo + ehi)
                ctr_w = ctr_w + c_shift[0] * r_ax + c_shift[1] * f_ax + max(0.0, c_shift[2]) * u_ax
        hu = max(0.14, min(0.50, float(rad[2]) * 2.18))
    elif size[2] > 0.65:
        head_z0 = hi[2] - 0.145 * size[2]
        head_pts = pts_loc[pts_loc[:, 2] >= head_z0]
        if len(head_pts) >= 12:
            hlo, hhi = head_pts.min(axis=0), head_pts.max(axis=0)
            hsz = np.maximum(hhi - hlo, 0.06)
            hu = float(max(0.14, min(0.45, hsz[2])))
            cloc = np.array([0.5 * (hlo[0] + hhi[0]), 0.5 * (hlo[1] + hhi[1]), hlo[2] + 0.56 * hsz[2]], dtype=np.float64)
            ctr_w = origin_w + cloc[0] * r_ax + cloc[1] * f_ax + cloc[2] * u_ax
            rad = np.array([0.47 * hsz[0], 0.47 * hsz[1], 0.43 * hsz[2]], dtype=np.float64)
        else:
            return hsc.default_head_frame(), bvh
    else:
        hu = float(max(0.14, min(0.50, size[2])))
        cloc = np.array([0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]), lo[2] + 0.58 * size[2]], dtype=np.float64)
        ctr_w = origin_w + cloc[0] * r_ax + cloc[1] * f_ax + cloc[2] * u_ax
        rad = np.array([0.48 * size[0], 0.48 * size[1], 0.42 * size[2]], dtype=np.float64)

    return hsc.HeadFrame(center=ctr_w, radii=rad, hu=hu, right=r_ax, forward=f_ax, up=u_ax), bvh


def eval_scalp_signed_dist_bvh(pts_world, bvh):
    """Evaluate exact signed distances (m, positive outside, negative inside) against evaluated head BVH."""
    pts = np.asarray(pts_world, dtype=np.float64)
    out = np.empty(len(pts), dtype=np.float64)
    for i in range(len(pts)):
        v = Vector((float(pts[i, 0]), float(pts[i, 1]), float(pts[i, 2])))
        loc, nrm, _fi, dist = bvh.find_nearest(v)
        if loc is None or nrm.length < 1e-6:
            out[i] = float(dist) if loc is not None else 0.05
        else:
            out[i] = float((v - loc).dot(nrm.normalized()))
    return out


def clear_guides_against_bvh(guides, bvh, min_clear_m=0.0028):
    """Push any sample (k=0..N-1) penetrating or closer than effective ribbon clearance out along evaluated normal."""
    if bvh is None:
        return
    from . import guide_cage_overlap as gco
    for g in guides:
        pts = g.points
        _oo, in_ext = gco._profile_extents(getattr(g, "profile", "CRESCENT"))
        w_max = float(np.max(g.widths_m)) if len(g.widths_m) else 0.0
        eff_clr = float(min_clear_m) + in_ext * float(g.thickness_m) + (0.5 * w_max) ** 2 / 0.16
        for k in range(len(pts)):
            v = Vector(pts[k].tolist())
            loc, nrm, _fi, dist = bvh.find_nearest(v)
            if loc is None or nrm.length < 1e-6:
                continue
            n = nrm.normalized()
            sd = float((v - loc).dot(n))
            if sd >= eff_clr:
                continue
            # Never skip deeply penetrating samples (sd < 0) even if dist > 0.045 m!
            if sd >= 0.0 and dist > 0.06:
                continue
            v = v + n * (eff_clr - sd + 0.0005)
            pts[k] = np.array([v.x, v.y, v.z], dtype=np.float64)
        g.root_xyz = pts[0].copy()


def create_staging_material(name, rgba, *, roughness=0.35, alpha=1.0):
    """Create a fresh isolated generated material datablock with zero leak on setup failure."""
    mat = bpy.data.materials.new(name)
    try:
        mat["angelo_hair_generated_mat"] = True
        mat.diffuse_color = (float(rgba[0]), float(rgba[1]), float(rgba[2]), float(alpha))
        nt = getattr(mat, "node_tree", None)
        if nt is not None:
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                bsdf.inputs["Base Color"].default_value = (float(rgba[0]), float(rgba[1]), float(rgba[2]), 1.0)
                bsdf.inputs["Roughness"].default_value = float(roughness)
                if "Alpha" in bsdf.inputs:
                    bsdf.inputs["Alpha"].default_value = float(alpha)
    except Exception:
        if getattr(mat, "users", 0) == 0:
            bpy.data.materials.remove(mat)
        raise
    return mat


def world_pts_to_root_local(pts, inv_root):
    if inv_root is None:
        return pts
    out = np.empty_like(pts, dtype=np.float64)
    for i in range(len(pts)):
        v = inv_root @ Vector((float(pts[i, 0]), float(pts[i, 1]), float(pts[i, 2])))
        out[i] = (v.x, v.y, v.z)
    return out


def _new_tracked_obj(name, data, staged):
    """Create a Blender object and register it in ``staged`` immediately, freeing ``data`` on failure."""
    try:
        obj = bpy.data.objects.new(name, data)
    except Exception:
        if data is not None and getattr(data, "users", 0) == 0:
            if isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)
            elif isinstance(data, bpy.types.Curve):
                bpy.data.curves.remove(data)
        raise
    if staged is not None:
        staged.append(obj)
    return obj


def build_guide_curve_obj(name, points_local, mat, *, root, col, group_id, role="guide", visible=True, bevel_m=0.0018, in_front=False, lock_id="", staged=None):
    cdata = bpy.data.curves.new(name, type="CURVE")
    try:
        cdata.dimensions, cdata.bevel_depth, cdata.bevel_resolution, cdata.use_fill_caps = "3D", float(bevel_m), 2, True
        sp = cdata.splines.new("POLY")
        sp.points.add(len(points_local) - 1)
        for idx, pt in enumerate(points_local):
            sp.points[idx].co = (float(pt[0]), float(pt[1]), float(pt[2]), 1.0)
        cdata.materials.append(mat)
    except Exception:
        if getattr(cdata, "users", 0) == 0:
            bpy.data.curves.remove(cdata)
        raise
    obj = _new_tracked_obj(name, cdata, staged)
    obj.parent = root
    obj[gcs.HAIR_GUIDE_OWNER_PROP], obj[gcs.HAIR_GUIDE_GROUP_PROP], obj[gcs.HAIR_GUIDE_ROLE_PROP] = root.name, str(group_id), str(role)
    if lock_id:
        obj["angelo_hair_lock_id"] = str(lock_id)
    obj.hide_viewport, obj.hide_render, obj.show_in_front = not bool(visible), True, bool(in_front)
    col.objects.link(obj)
    return obj


def build_root_markers(root_name, guides, inv_root, root, col, *, desired_mats=None, staged=None):
    bm, mesh = bmesh.new(), None
    try:
        mesh = bpy.data.meshes.new(f"{root_name}_Roots")
        for g in guides:
            if not g.visible:
                continue
            ret = bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.0028)
            v_off = inv_root @ Vector(g.root_xyz.tolist())
            for v in ret["verts"]:
                v.co += v_off
        bm.to_mesh(mesh)
    except Exception:
        if mesh is not None and getattr(mesh, "users", 0) == 0:
            bpy.data.meshes.remove(mesh)
        raise
    finally:
        bm.free()
    obj = _new_tracked_obj(f"{root_name}_Roots", mesh, staged)
    obj.parent = root
    obj[gcs.HAIR_GUIDE_OWNER_PROP], obj[gcs.HAIR_GUIDE_ROLE_PROP], obj.hide_render = root.name, "roots", True
    rmat = create_staging_material(f"_tmp_{root_name}_RootMat", (0.14, 0.16, 0.22, 1.0), roughness=0.25)
    if desired_mats is not None:
        desired_mats.append((rmat, f"{root_name}_RootMat"))
    obj.data.materials.append(rmat)
    col.objects.link(obj)
    return obj


def build_ornament_objs(root_name, ornaments, inv_root, root, col, *, desired_mats=None, staged=None):
    created = []
    for orn in ornaments:
        bm, mesh = bmesh.new(), None
        try:
            mesh = bpy.data.meshes.new(f"{root_name}_Orn_{orn.step_id}")
            bmesh.ops.create_icosphere(bm, subdivisions=2, radius=max(0.008, orn.radius_m * 0.45))
            bm.to_mesh(mesh)
        except Exception:
            if mesh is not None and getattr(mesh, "users", 0) == 0:
                bpy.data.meshes.remove(mesh)
            raise
        finally:
            bm.free()
        o_obj = _new_tracked_obj(f"{root_name}_Orn_{orn.step_id}", mesh, staged)
        o_obj.location, o_obj.parent = inv_root @ Vector(orn.position.tolist()), root
        o_mat = create_staging_material(f"_tmp_{root_name}_OrnMat_{orn.step_id}", (*orn.color_rgb, 1.0), roughness=0.32)
        if desired_mats is not None:
            desired_mats.append((o_mat, f"{root_name}_OrnMat_{orn.step_id}"))
        o_obj.data.materials.append(o_mat)
        o_obj[gcs.HAIR_GUIDE_OWNER_PROP], o_obj[gcs.HAIR_GUIDE_ROLE_PROP], o_obj["angelo_hair_ornament"] = root.name, "ornament", orn.ornament_kind
        col.objects.link(o_obj)
        created.append(o_obj)
    return created


def count_target_material_uses(targets):
    """Count distinct Mesh datablocks per material across ``targets`` for safe shared-material isolation."""
    uses, seen = {}, set()
    for obj in targets:
        m = getattr(obj, "data", None)
        if m is not None and id(m) not in seen:
            seen.add(id(m))
            mat = m.materials[0] if getattr(m, "materials", None) else None
            if mat is not None:
                uses[mat] = uses.get(mat, 0) + 1
    return uses


def prepare_dye_targets(targets):
    """Two-pass order-independent isolation of shared Mesh & Material datablocks before ZONE_DYE."""
    for obj in targets:
        mesh = getattr(obj, "data", None)
        if mesh is not None and getattr(mesh, "users", 1) > 1:
            obj.data = mesh.copy()
    target_mat_uses, cloned_mats = count_target_material_uses(targets), {}
    for obj in targets:
        mesh = getattr(obj, "data", None)
        if mesh is not None and getattr(mesh, "materials", None) and mesh.materials[0] is not None:
            mat = mesh.materials[0]
            if mat not in cloned_mats and getattr(mat, "users", 1) > target_mat_uses.get(mat, 0):
                cloned_mats[mat] = mat.copy()
            if mat in cloned_mats:
                mesh.materials[0] = cloned_mats[mat]
    return targets


def _numeric_rows(rows, width, label):
    if not isinstance(rows, list) or not all(
        isinstance(row, list) and len(row) == width and all(type(x) in (int, float) for x in row)
        for row in rows
    ):
        raise ValueError(f"Malformed {label}")
    try:
        values = np.asarray(rows, dtype=np.float64)
    except OverflowError as exc:
        raise ValueError(f"Out of range {label}") from exc
    if not np.all(np.isfinite(values)):
        raise ValueError(f"Non-finite {label}")
    return values


def _cage_transform(source, metadata):
    current = np.asarray(source.matrix_world, dtype=np.float64)
    # Cages predating the recorded build transform stored centerlines relative to identity.
    build = np.eye(4)
    if "root_matrix_world" in metadata:
        build = _numeric_rows(metadata["root_matrix_world"], 4, "root_matrix_world")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            for matrix in (build, current):
                if (matrix.shape != (4, 4) or not np.isfinite(matrix).all()
                        or not np.array_equal(matrix[3], [0, 0, 0, 1]) or np.linalg.matrix_rank(matrix[:3, :3]) < 3):
                    raise ValueError(f"Malformed or singular root_matrix_world on Guide Cage '{source.name}'")
            delta = current @ np.linalg.inv(build)
            if not np.isfinite(delta).all():
                raise ValueError(f"Non-finite Guide Cage transform on '{source.name}'")
            return delta
    except (FloatingPointError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"Invalid root_matrix_world on Guide Cage '{source.name}'") from exc


def extract_cage_empty_guides(source_obj, scene, curve_extract_fn):
    """Extract world-space guide polylines from an EMPTY Guide Cage (CURVE guides or MESH-only spec centerlines)."""
    sc = scene if scene is not None else getattr(bpy.context, "scene", None)
    is_cage = gcs.HAIR_GUIDE_CAGE_PROP in source_obj
    kids = owned_children_in_scene(source_obj, sc) if is_cage else [c for c in source_obj.children if sc is None or is_in_scene(c, sc)]
    act_sc = getattr(bpy.context, "scene", None) if getattr(bpy, "context", None) is not None else None
    def _vis(ch):
        return (not ch.hide_viewport) and (ch.visible_get() if (sc is act_sc and hasattr(ch, "visible_get")) else True)
    guide_curves = [ch for ch in kids if ch.type == "CURVE" and ch.get(gcs.HAIR_GUIDE_ROLE_PROP) == "guide"]
    out = [s for ch in guide_curves if _vis(ch) for s in (curve_extract_fn(ch, sc) or ())] if guide_curves else []
    if not is_cage:
        return out or None
    # A hidden guide intentionally suppresses its paired mesh. Only unpaired meshes need the spec.
    curve_lids = {ch.get("angelo_hair_lock_id") for ch in guide_curves if ch.get("angelo_hair_lock_id")}
    mesh_lids = set()
    for ch in kids:
        if ch.type != "MESH" or not _vis(ch):
            continue
        if ch.get("angelo_hair_ornament") or ch.get(gcs.HAIR_GUIDE_ROLE_PROP) in ("roots", "ornament"):
            continue
        lid = ch.get("angelo_hair_lock_id")
        if not isinstance(lid, str) or not lid.strip():
            raise ValueError(f"Visible mesh '{ch.name}' missing angelo_hair_lock_id on Guide Cage '{source_obj.name}'")
        if lid in mesh_lids:
            raise ValueError(f"Duplicate visible lock '{lid}' on Guide Cage '{source_obj.name}'")
        mesh_lids.add(lid)
    vis_lids = mesh_lids - curve_lids
    if vis_lids:
        raw_spec = source_obj.get("angelo_hair_spec_json")
        if not raw_spec:
            raise ValueError(f"Guide Cage '{source_obj.name}' has {len(vis_lids)} visible mesh lock(s) missing angelo_hair_spec_json")
        spec = json.loads(str(raw_spec))
        if not isinstance(spec, dict) or not isinstance(spec.get("layers"), list):
            raise ValueError(f"Malformed angelo_hair_spec_json on Guide Cage '{source_obj.name}'")
        raw_cm = json.loads(str(source_obj[gcs.HAIR_GUIDE_CAGE_PROP]))
        if not isinstance(raw_cm, dict):
            raise ValueError(f"Malformed {gcs.HAIR_GUIDE_CAGE_PROP} on Guide Cage '{source_obj.name}'")
        delta_mw = _cage_transform(source_obj, raw_cm)
        rot3, tr3 = delta_mw[:3, :3].T, delta_mw[:3, 3][None, :]
        matched_lids = set()
        for ly in spec["layers"]:
            if not isinstance(ly, dict) or not isinstance(ly.get("locks"), list):
                raise ValueError(f"Malformed layer entry in angelo_hair_spec_json on '{source_obj.name}'")
            for lk in (ly.get("locks") or ()):
                if not isinstance(lk, dict):
                    raise ValueError(f"Malformed lock entry in angelo_hair_spec_json on '{source_obj.name}'")
                lid = str(lk.get("id") or "")
                if lid in vis_lids:
                    if lid in matched_lids:
                        raise ValueError(f"Duplicate spec descriptor for lock '{lid}' on Guide Cage '{source_obj.name}'")
                    pts = _numeric_rows(lk.get("points_xyz"), 3, f"points_xyz for lock '{lid}'")
                    with np.errstate(over="ignore", invalid="ignore"):
                        world = pts @ rot3 + tr3 if len(pts) >= 2 else None
                    if world is None or not np.isfinite(world).all():
                        raise ValueError(f"Malformed points_xyz for lock '{lid}' on Guide Cage '{source_obj.name}'")
                    out.append(world)
                    matched_lids.add(lid)
        missing_lids = sorted(vis_lids - matched_lids)
        if missing_lids:
            raise ValueError(f"Guide Cage '{source_obj.name}' missing spec centerlines for visible lock(s): {missing_lids[:5]}")
    return out or None


def inspect_live_children(root_obj, *, scene=None, owner_label=None):
    owned = owned_children_in_scene(root_obj, scene, owner_label)
    curves = [c for c in owned if c.type == "CURVE" and c.get(gcs.HAIR_GUIDE_ROLE_PROP) == "guide"]
    meshes = [c for c in owned if c.type == "MESH" and c.get(gcs.HAIR_GUIDE_ROLE_PROP) == "mesh"]
    return {
        "live_guide_curves": len(curves), "live_visible_curves": sum(1 for c in curves if not c.hide_viewport),
        "live_lock_meshes": len(meshes), "live_rigs": [c.name for c in owned if c.type == "ARMATURE"],
        "live_ornaments": sum(1 for c in owned if c.get("angelo_hair_ornament")),
        "lock_ids": [str(m.get("angelo_hair_lock_id") or "") for m in meshes],
    }


def build_strand_quad_mesh(mesh_name, guide, *, profile="CRESCENT", head_frame=None, world_to_local=None):
    """Build clean quad-strip lock mesh with non-degenerate strip UVs and outward cranial frames."""
    from . import guide_cage_overlap as gco
    pts_w, widths, thick = guide.points, guide.widths_m, guide.thickness_m
    n = len(pts_w)
    frames = gco.outward_ribbon_frames(head_frame, pts_w) if head_frame is not None else hsc.parallel_transport_frames(pts_w)
    normals, binormals = gco.twisted_axes(frames, guide.twist_rad)
    ring, closed = gco.profile_ring_coords(str(profile or guide.profile or "CRESCENT").upper())
    k_ring = len(ring)

    seg_s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(pts_w, axis=0), axis=1))])
    v_coords = seg_s / max(float(seg_s[-1]), 1e-5)
    u_coords = np.linspace(0.0, 1.0, k_ring + 1) if closed else np.linspace(0.0, 1.0, k_ring)

    bm, mesh = bmesh.new(), None
    try:
        mesh = bpy.data.meshes.new(mesh_name)
        uv_layer = bm.loops.layers.uv.new("UVMap")
        vert_rings = []
        w_max = max(float(widths.max()), 1e-5)
        for i in range(n):
            b_dir, n_dir = binormals[i], normals[i]
            w_i, t_i, row_v = float(widths[i]), float(thick) * max(0.18, float(widths[i]) / w_max), []
            for sx, sy in ring:
                vec = Vector((pts_w[i] + (sx * w_i) * b_dir + (sy * t_i) * n_dir).tolist())
                if world_to_local is not None:
                    vec = world_to_local @ vec
                row_v.append(bm.verts.new(vec))
            vert_rings.append(row_v)
        bm.verts.ensure_lookup_table()
        edge_count = k_ring if closed else (k_ring - 1)
        for i in range(n - 1):
            r0, r1 = vert_rings[i], vert_rings[i + 1]
            for j in range(edge_count):
                jn, u0, u1 = (j + 1) % k_ring, float(u_coords[j]), float(u_coords[j + 1])
                try:
                    f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
                    f.smooth = True
                    for loop, uv in zip(f.loops, ((u0, float(v_coords[i])), (u1, float(v_coords[i])), (u1, float(v_coords[i + 1])), (u0, float(v_coords[i + 1])))):
                        loop[uv_layer].uv = uv
                except ValueError:
                    continue
        bm.normal_update()
        bm.to_mesh(mesh)
    except Exception:
        if mesh is not None and getattr(mesh, "users", 0) == 0:
            bpy.data.meshes.remove(mesh)
        raise
    finally:
        bm.free()
    return mesh
