# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged Blender 5.3 kernel for the `generate` procedural kit action (all 13 kits + optional live GN)."""

import copy
import math

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

from .action_budget import _update_stage
from .action_context import _check_counts, _readback
from .action_object_management import MASTER_COLLECTION
from .generate_kit_arch_math import MeshBuilder
from .generate_kit_gn import attach_live_gn_modifier
from .generate_kit_nature_math import _add_displaced_blob
from .generate_kit_spec import LIVE_GN_GENERATORS, dispatch_kit_math
from .program_names import name_created
from .refusal_codes import RefusalError

_AUTO_SMOOTH_ANGLE_RAD = math.radians(35.0) + 1e-6


def _apply_bm_shading(bm, shade):
    mode = str(shade or "AUTO_SMOOTH").upper()
    if mode == "FLAT":
        for f in bm.faces:
            f.smooth = False
        for e in bm.edges:
            e.smooth = False
    elif mode == "SMOOTH":
        for f in bm.faces:
            f.smooth = True
        for e in bm.edges:
            e.smooth = True
    else:  # AUTO_SMOOTH
        for f in bm.faces:
            f.smooth = True
        for e in bm.edges:
            e.smooth = (e.calc_face_angle(0.0) <= _AUTO_SMOOTH_ANGLE_RAD) if e.is_manifold else True


def populate_mesh_from_data(mesh, verts, faces, uvs=None, shade="AUTO_SMOOTH"):
    """Populate an owned ``bpy.types.Mesh`` from pure-Python ``(verts, faces, uvs)``."""
    _check_counts(len(verts), max(len(verts), len(faces) * 2), len(faces))
    bm = bmesh.new()
    try:
        bm_verts = []
        for p in verts:
            x, y, z = float(p[0]), float(p[1]), float(p[2])
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                raise RefusalError("Generated mesh contains non-finite vertex coordinates", code="VALIDATION")
            if max(abs(x), abs(y), abs(z)) > 100000.0:
                raise RefusalError("Generated mesh coordinates exceed finite bounds", code="VALIDATION")
            bm_verts.append(bm.verts.new((x, y, z)))
        uv_layer = bm.loops.layers.uv.new("UVMap") if uvs else None
        for fi, f in enumerate(faces):
            try:
                face = bm.faces.new([bm_verts[int(i)] for i in f])
            except (ValueError, IndexError) as err:
                raise RefusalError(f"Generated mesh face {fi} is invalid: {err}", code="VALIDATION") from err
            if uv_layer is not None and fi < len(uvs):
                fuv = uvs[fi]
                for lp, uv in zip(face.loops, fuv):
                    lp[uv_layer].uv = (float(uv[0]), float(uv[1]))
        bm.normal_update()
        _apply_bm_shading(bm, shade)
        _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()


def create_generated_mesh_data(context, name, generator, kit_params, seed=42, shade="AUTO_SMOOTH"):
    """Build a tracked staged ``Mesh`` datablock via pure-Python kit math and return ``(mesh, meta)``."""
    try:
        verts, faces, uvs, meta = dispatch_kit_math(generator, kit_params, seed=seed)
    except ValueError as err:
        raise RefusalError(f"generate {generator}: {err}", code="VALIDATION") from err
    mesh = context.track_id(bpy.data.meshes.new(name + " Mesh"))
    populate_mesh_from_data(mesh, verts, faces, uvs, shade=shade)
    return mesh, meta


def _build_polyline_mesh(context, name, points):
    """Build an edge-only polyline mesh for live GN PIPE conversion."""
    mesh = context.track_id(bpy.data.meshes.new(name + " Path"))
    bm = bmesh.new()
    try:
        vs = [bm.verts.new((float(p[0]), float(p[1]), float(p[2]))) for p in points]
        for i in range(len(vs) - 1):
            bm.edges.new((vs[i], vs[i + 1]))
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()
    return mesh


def _build_bounds_plane_mesh(context, name, bmin, bmax):
    """Build a single-quad host surface matching scatter bounds for live GN SCATTER."""
    mesh = context.track_id(bpy.data.meshes.new(name + " Bounds"))
    z = 0.5 * (float(bmin[2]) + float(bmax[2]))
    verts = [
        (float(bmin[0]), float(bmin[1]), z), (float(bmax[0]), float(bmin[1]), z),
        (float(bmax[0]), float(bmax[1]), z), (float(bmin[0]), float(bmax[1]), z),
    ]
    populate_mesh_from_data(mesh, verts, [(0, 1, 2, 3)], [[(0, 0), (1, 0), (1, 1), (0, 1)]], shade="FLAT")
    return mesh


def apply_optional_material(context, obj, material_name):
    """Attach an existing staged/scene material or create a tracked Principled material."""
    if not material_name or obj.type != "MESH" or obj.data is None:
        return None
    defined = context.extras.get("program_materials") or {}
    cache = context.extras.setdefault("v330_staged_materials", {})
    mat = None
    if material_name in cache:
        cand = bpy.data.materials.get(cache[material_name])
        if cand is not None and cand in context.owned_ids:
            mat = cand
    if mat is None and material_name in defined:
        cand = bpy.data.materials.get(defined[material_name]["id"])
        if cand is not None and cand in context.owned_ids:
            mat = cand
    if mat is None:
        for other in list(context.objects.values()) + list(context.aliases.values()):
            for sl in getattr(other, "material_slots", ()):
                if sl.material is not None and sl.material.name == material_name and sl.material in context.owned_ids:
                    mat = sl.material
                    break
            if mat is not None:
                break
    if mat is None:
        existing = bpy.data.materials.get(material_name)
        if existing is not None and getattr(existing, "library", None) is None:
            mat = context.track_id(existing.copy())
            if mat.node_tree is not None:
                context.owned_ids.add(mat.node_tree)
        else:
            mat = context.track_id(bpy.data.materials.new(material_name))
            mat.use_nodes = True
            if mat.node_tree is not None:
                context.owned_ids.add(mat.node_tree)
    cache[material_name] = mat.name
    if obj.data.materials:
        obj.data.materials[0] = mat
    else:
        obj.data.materials.append(mat)
    if obj.material_slots:
        obj.material_slots[0].material = mat
    return material_name


def record_optional_collection(context, reference, committed_name, collection_name):
    """Record collection placement intent on staged context extras."""
    if not collection_name:
        return None
    known = set(context.extras.get("scene_collections", ())) | {MASTER_COLLECTION}
    created = context.extras.setdefault("created_collections", [])
    if collection_name not in known and collection_name not in created:
        created.append(collection_name)
    if reference:
        context.extras.setdefault("memberships", {})[reference] = [collection_name]
    else:
        context.extras.setdefault("named_memberships", {})[committed_name] = [collection_name]
    return collection_name


def apply_object_transform_deg(obj, location, rotation_deg, scale):
    obj.location = (float(location[0]), float(location[1]), float(location[2]))
    obj.rotation_mode = "XYZ"
    obj.rotation_euler = (
        math.radians(float(rotation_deg[0])),
        math.radians(float(rotation_deg[1])),
        math.radians(float(rotation_deg[2])),
    )
    obj.scale = (float(scale[0]), float(scale[1]), float(scale[2]))


def _project_scatter_onto_surface(context, surface_obj, placements, align_normal):
    """Raycast scatter placements vertically onto ``surface_obj`` via BVHTree."""
    if surface_obj is None or surface_obj.type != "MESH" or surface_obj.data is None:
        return placements
    _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    eval_surf = surface_obj.evaluated_get(depsgraph)
    mw = eval_surf.matrix_world.copy()
    try:
        mi = mw.inverted()
    except ValueError:
        return placements
    n_mat = mi.transposed().to_3x3()
    bvh = BVHTree.FromObject(eval_surf, depsgraph)
    z_top = max((mw @ Vector(c)).z for c in eval_surf.bound_box) + 5.0
    dir_w = Vector((0.0, 0.0, -1.0))
    dir_l = (mi.to_3x3() @ dir_w).normalized()
    projected = []
    for pl in placements:
        x, y, _ = pl["location"]
        hit_l, norm_l, _idx, _dist = bvh.ray_cast(mi @ Vector((x, y, z_top)), dir_l)
        if hit_l is None:
            continue
        hit_w = mw @ hit_l
        norm_w = (n_mat @ norm_l).normalized()
        if norm_w.z < 0.0:
            norm_w = -norm_w
        entry = dict(pl, location=[round(hit_w.x, 6), round(hit_w.y, 6), round(hit_w.z, 6)],
                     normal=[round(norm_w.x, 6), round(norm_w.y, 6), round(norm_w.z, 6)])
        if align_normal:
            q_align = Vector((0.0, 0.0, 1.0)).rotation_difference(norm_w)
            q_yaw = Euler((0.0, 0.0, math.radians(pl["rotation_deg"][2])), "XYZ").to_quaternion()
            eu = (q_align @ q_yaw).to_euler("XYZ")
            entry["rotation_deg"] = [round(math.degrees(eu.x), 4), round(math.degrees(eu.y), 4),
                                     round(math.degrees(eu.z), 4)]
        projected.append(entry)
    return projected


def _build_scatter_proxy_mesh(context, name, kp, placements, seed, shade, inv_matrix=None):
    """Build watertight scatter proxy mesh directly from projected ``placements``."""
    min_dist = max(0.0, float(kp.get("min_distance", 0.5)))
    eff_seed = int(seed if kp.get("seed") is None else kp["seed"])
    marker_r = max(0.05, min(0.25, (min_dist * 0.25) if min_dist > 0.0 else 0.12))
    mb = MeshBuilder()
    for pl in placements:
        loc_v = Vector(pl["location"])
        if inv_matrix is not None:
            loc_v = inv_matrix @ loc_v
        r = marker_r * float(pl["scale"][0])
        _add_displaced_blob(mb, (loc_v.x, loc_v.y, loc_v.z), r, 1, 0.18, 0.25, eff_seed + int(pl["index"]) * 17, seat_z=True)
    verts, faces, uvs, pmeta = mb.finalize(
        "SCATTER",
        requested_count=int(kp.get("count", 24)),
        placed_count=len(placements),
        min_distance=min_dist,
        align_normal=bool(kp.get("align_normal", False)),
        seed=eff_seed,
        placements=placements,
    )
    mesh = context.track_id(bpy.data.meshes.new(name + " Mesh"))
    if verts and faces:
        populate_mesh_from_data(mesh, verts, faces, uvs, shade=shade)
    return mesh, pmeta


def apply_generate(context, operation):
    """Execute staged `generate` action for any of the 13 procedural kits."""
    params = operation["parameters"]
    gen = params["generator"]
    kp = params["params"]
    seed = int(params.get("seed", 42))
    live = bool(params.get("live_modifier", False))
    name = params["name"]
    parent_obj = context.resolve(params["parent"]) if params.get("parent") else None

    gn_info = None
    meta = {}
    instanced_children = []

    if live:
        if gen not in LIVE_GN_GENERATORS:
            raise RefusalError(f"generate live_modifier=True is unsupported for {gen}", code="VALIDATION")
        resolved_refs, ref_handles = {}, {}
        if gen == "PIPE":
            mesh = _build_polyline_mesh(context, name, kp["points"])
        elif gen == "SCATTER":
            if kp.get("surface"):
                resolved_refs["surface"] = context.resolve(kp["surface"])
                ref_handles["surface"] = kp["surface"]
            if kp.get("source"):
                resolved_refs["source"] = context.resolve(kp["source"])
                ref_handles["source"] = kp["source"]
            mesh = _build_bounds_plane_mesh(context, name, kp["bounds_min"], kp["bounds_max"])
        else:
            mesh = context.track_id(bpy.data.meshes.new(name + " Mesh"))
        obj = context.track_id(bpy.data.objects.new(name, mesh))
        defer_gn = (
            hasattr(context, "owned_ids")
            and hasattr(context, "node_graphs")
            and hasattr(context, "extras")
            and not getattr(context, "is_live_card", False)
        )
        if defer_gn:
            gname = f"Angelo Gen {gen.replace('_', ' ').title()}"
            gn_info = {"modifier": gname, "node_group": gname, "deferred_to_commit": True}
        else:
            gn_info = attach_live_gn_modifier(
                context, obj, gen, kp, seed=seed, resolved_refs=resolved_refs, ref_handles=ref_handles,
            )
        meta = {"generator": gen, "live_modifier": True, "gn": gn_info}
    else:
        mesh = None
        if gen == "SCATTER" and (kp.get("surface") or kp.get("source")):
            _, _, _, meta = dispatch_kit_math("SCATTER", kp, seed=seed)
            placements = list(meta.get("placements") or ())
            if kp.get("surface"):
                surf_obj = context.resolve(kp["surface"])
                placements = _project_scatter_onto_surface(context, surf_obj, placements, bool(kp.get("align_normal")))
                meta["placements"] = placements
                meta["placed_count"] = len(placements)
            src_obj = context.resolve(kp["source"]) if kp.get("source") else None
            if src_obj is not None and src_obj.type == "MESH" and src_obj.data is not None:
                obj = context.track_id(bpy.data.objects.new(name, None))
                obj.empty_display_type = "PLAIN_AXES"
                apply_object_transform_deg(obj, params["location"], params["rotation_deg"], params["scale"])
                if parent_obj is not None:
                    obj.parent = parent_obj
                context.add_object(obj, params.get("alias"))
                alias = ("$" + params["alias"]) if params.get("alias") else None
                committed = name_created(context, obj, name, alias, bpy.data.objects.get)
                record_optional_collection(context, alias, committed, params.get("collection"))
                _update_stage(context)
                pw = obj.matrix_world.copy()
                parent_inv = pw.inverted() if abs(pw.determinant()) > 1e-12 else Matrix.Identity(4)
                shared_mesh = context.track_id(src_obj.data.copy()) if placements else None
                for pl in placements:
                    inst_name = f"{name}_{pl['index']:03d}"
                    inst_obj = context.track_id(bpy.data.objects.new(inst_name, shared_mesh))
                    inst_m = Matrix.LocRotScale(
                        Vector(pl["location"]),
                        Euler([math.radians(float(a)) for a in pl["rotation_deg"]], "XYZ"),
                        Vector(pl["scale"]),
                    )
                    loc_l, rot_q, scl_l = (parent_inv @ inst_m).decompose()
                    inst_obj.location = loc_l
                    inst_obj.rotation_mode = "XYZ"
                    inst_obj.rotation_euler = rot_q.to_euler("XYZ")
                    inst_obj.scale = scl_l
                    inst_obj.parent = obj
                    inst_obj.matrix_parent_inverse = Matrix.Identity(4)
                    context.add_object(inst_obj, None)
                    c_inst = name_created(context, inst_obj, inst_name, None, bpy.data.objects.get, requested=False)
                    record_optional_collection(context, None, c_inst, params.get("collection"))
                    instanced_children.append(c_inst)
                _update_stage(context)
                return _readback(
                    obj, operation, object=committed, created=True, alias=alias,
                    generator=gen, live_modifier=False, instances=instanced_children,
                    placed_count=len(instanced_children), meta=meta,
                )
            if kp.get("surface"):
                basis = Matrix.LocRotScale(
                    Vector(params["location"]),
                    Euler([math.radians(float(a)) for a in params["rotation_deg"]], "XYZ"),
                    Vector(params["scale"]),
                )
                pw = (parent_obj.matrix_world @ basis) if parent_obj is not None else basis
                inv_m = pw.inverted() if abs(pw.determinant()) > 1e-12 else Matrix.Identity(4)
                mesh, meta = _build_scatter_proxy_mesh(context, name, kp, placements, seed, params["shade"], inv_matrix=inv_m)
        if mesh is None:
            mesh, meta = create_generated_mesh_data(context, name, gen, kp, seed=seed, shade=params["shade"])
        obj = context.track_id(bpy.data.objects.new(name, mesh))

    pre_key = obj.name
    apply_object_transform_deg(obj, params["location"], params["rotation_deg"], params["scale"])
    if parent_obj is not None:
        obj.parent = parent_obj
    mat_used = apply_optional_material(context, obj, params.get("material"))
    context.add_object(obj, params.get("alias"))
    alias = ("$" + params["alias"]) if params.get("alias") else None
    committed = name_created(context, obj, name, alias, bpy.data.objects.get)
    if live and gn_info and gn_info.get("deferred_to_commit"):
        context.extras.setdefault("v330_live_kit_gn", []).append({
            "target": alias or committed,
            "generator": gen,
            "params": copy.deepcopy(kp),
            "seed": seed,
            "ref_handles": dict(ref_handles),
        })
    elif live and gn_info and "v330_gn_inputs" in context.extras and pre_key in context.extras["v330_gn_inputs"]:
        entry = context.extras["v330_gn_inputs"].pop(pre_key)
        context.extras["v330_gn_inputs"][alias or committed] = entry
    col_used = record_optional_collection(context, alias, committed, params.get("collection"))
    _update_stage(context)
    return _readback(
        obj, operation,
        object=committed,
        created=True,
        alias=alias,
        generator=gen,
        live_modifier=live,
        material=mat_used,
        collection=col_used,
        gn=gn_info,
        meta=meta,
    )
