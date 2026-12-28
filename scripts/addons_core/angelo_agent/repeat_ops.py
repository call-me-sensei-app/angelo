# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged Blender 5.3 kernel for ``repeat`` (deterministic multi-instance placement, 1 Undo)."""

import bisect
import math

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

from . import batch_spec, stage_copy
from .action_batch import COPIES as _BATCH_COPIES
from .action_budget import _update_stage, assert_evaluation_budget
from .action_object_management import DUPLICABLE, _extras, _membership
from .action_schema_types import MAX_EDGES, MAX_EVALUATED_VERTICES, MAX_FACES, MAX_OPERATIONS, MAX_VERTICES
from .mesh_from_data_ops import apply_inline_material, apply_inline_parent, stage_collection_link
from .program_names import current_name, name_created, park_temporary_names, rename_new_object
from .refusal_codes import RefusalError
from .repeat_spec import MAX_REPEAT_COUNT, expand_repeat_transforms, sample_cubic_bezier
from .safe_math_noise import hash1


def _build_inline_primitive_mesh(context, spec):
    """Build a tracked staged Mesh datablock for an inline ``repeat`` primitive spec."""
    mesh = context.track_id(bpy.data.meshes.new(spec.get("name", "RepeatItem") + " Mesh"))
    bm = bmesh.new()
    try:
        prim = str(spec["primitive"]).upper()
        if prim == "CUBE":
            bmesh.ops.create_cube(bm, size=float(spec.get("size", 1.0)))
        elif prim == "PLANE":
            s = 0.5 * float(spec.get("size", 1.0))
            vs = [bm.verts.new(co) for co in ((-s, -s, 0.0), (s, -s, 0.0), (s, s, 0.0), (-s, s, 0.0))]
            bm.faces.new(vs)
        elif prim == "UV_SPHERE":
            bmesh.ops.create_uvsphere(
                bm,
                u_segments=int(spec.get("segments", 24)),
                v_segments=int(spec.get("rings", 12)),
                radius=float(spec.get("radius", 0.5)),
            )
        elif prim == "ICO_SPHERE":
            bmesh.ops.create_icosphere(
                bm,
                subdivisions=int(spec.get("subdivisions", 2)),
                radius=float(spec.get("radius", 0.5)),
            )
        elif prim in ("CYLINDER", "CONE"):
            r1 = float(spec.get("radius", 0.5))
            r2 = r1 if prim == "CYLINDER" else float(spec.get("radius_top", 0.0))
            bmesh.ops.create_cone(
                bm,
                cap_ends=bool(spec.get("cap_ends", True)),
                cap_tris=False,
                segments=int(spec.get("segments", 24)),
                radius1=r1,
                radius2=r2,
                depth=float(spec.get("depth", 1.0)),
            )
        elif prim == "CIRCLE":
            bmesh.ops.create_circle(
                bm,
                cap_ends=bool(spec.get("fill", True)),
                cap_tris=False,
                segments=int(spec.get("segments", 24)),
                radius=float(spec.get("radius", 0.5)),
            )
        elif prim == "TORUS":
            maj_s, min_s = int(spec.get("major_segments", 32)), int(spec.get("minor_segments", 12))
            maj_r, min_r = float(spec.get("major_radius", 1.0)), float(spec.get("minor_radius", 0.25))
            rings = []
            for i in range(maj_s):
                a = 2.0 * math.pi * i / maj_s
                ca, sa = math.cos(a), math.sin(a)
                ring = []
                for j in range(min_s):
                    b = 2.0 * math.pi * j / min_s
                    rad = maj_r + math.cos(b) * min_r
                    ring.append(bm.verts.new((rad * ca, rad * sa, math.sin(b) * min_r)))
                rings.append(ring)
            for i in range(maj_s):
                r0, r1 = rings[i], rings[(i + 1) % maj_s]
                for j in range(min_s):
                    bm.faces.new((r0[j], r1[j], r1[(j + 1) % min_s], r0[(j + 1) % min_s]))
        else:
            raise RefusalError(f"Unsupported repeat inline primitive {prim!r}", code="VALIDATION")
        bm.normal_update()
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()
    return mesh


def _extract_curve_points(context, curve_ref):
    """Extract world-space evaluated polyline points from a staged Curve or Mesh object."""
    obj = context.resolve(curve_ref)
    _update_stage(context)
    mw = obj.matrix_world.copy()
    pts = []
    if obj.type == "CURVE" and obj.data is not None and obj.data.splines:
        sp = obj.data.splines[0]
        cyclic = bool(getattr(sp, "use_cyclic_u", False))
        if sp.type == "BEZIER" and len(sp.bezier_points) >= 2:
            bps = sp.bezier_points
            res = max(2, int(getattr(sp, "resolution_u", 12) or 12))
            seg_count = len(bps) if cyclic else len(bps) - 1
            for i in range(seg_count):
                b0, b1 = bps[i], bps[(i + 1) % len(bps)]
                seg = sample_cubic_bezier(
                    tuple(mw @ b0.co), tuple(mw @ b0.handle_right),
                    tuple(mw @ b1.handle_left), tuple(mw @ b1.co),
                    steps=res,
                )
                pts.extend(seg if not pts else seg[1:])
        elif sp.type == "POLY" and len(sp.points) >= 2:
            pts = [tuple(mw @ Vector((p.co[0], p.co[1], p.co[2]))) for p in sp.points]
            if cyclic:
                pts.append(pts[0])
        else:
            eval_obj = obj.evaluated_get(context.view_layer.depsgraph)
            tmp_mesh = None
            try:
                tmp_mesh = eval_obj.to_mesh()
                if tmp_mesh is not None and len(tmp_mesh.vertices) >= 2:
                    pts = [tuple(mw @ v.co) for v in tmp_mesh.vertices]
                    if cyclic and pts[0] != pts[-1]:
                        pts.append(pts[0])
            finally:
                if tmp_mesh is not None:
                    eval_obj.to_mesh_clear()
            if len(pts) < 2 and len(sp.points) >= 2:
                pts = [tuple(mw @ Vector((p.co[0], p.co[1], p.co[2]))) for p in sp.points]
                if cyclic:
                    pts.append(pts[0])
    elif obj.type == "MESH" and obj.data is not None and len(obj.data.vertices) >= 2:
        pts = [tuple(mw @ v.co) for v in obj.data.vertices]
    if len(pts) < 2:
        raise RefusalError("repeat ALONG_CURVE target object has fewer than 2 curve/mesh points", code="VALIDATION")
    return pts


def _sample_surface_points(context, surface_ref, count, seed):
    """Deterministically area-weighted sample ``count`` ``(pos, normal)`` pairs on staged surface."""
    surf = context.resolve(surface_ref)
    if surf.type != "MESH" or surf.data is None or not len(surf.data.polygons):
        raise RefusalError("repeat ON_SURFACE target must be a MESH object with faces", code="VALIDATION")
    _update_stage(context)
    mw = surf.matrix_world.copy()
    nmat = mw.inverted().transposed().to_3x3() if abs(mw.determinant()) > 1e-12 else Matrix.Identity(3)
    mesh = surf.data
    mesh.calc_loop_triangles()
    tris, cdf, total = [], [], 0.0
    for lt in mesh.loop_triangles:
        p0 = mw @ mesh.vertices[lt.vertices[0]].co
        p1 = mw @ mesh.vertices[lt.vertices[1]].co
        p2 = mw @ mesh.vertices[lt.vertices[2]].co
        cr = (p1 - p0).cross(p2 - p0)
        area = 0.5 * cr.length
        if area <= 1e-12:
            continue
        nrm = (nmat @ Vector(lt.normal)).normalized() if lt.normal.length > 1e-9 else cr.normalized()
        total += area
        tris.append((p0, p1, p2, nrm))
        cdf.append(total)
    if not tris or total <= 1e-12:
        raise RefusalError("repeat ON_SURFACE mesh has zero surface area", code="VALIDATION")
    samples = []
    for idx in range(count):
        r0 = hash1(idx * 3, seed) * total
        r1 = math.sqrt(max(0.0, hash1(idx * 3 + 1, seed)))
        r2 = hash1(idx * 3 + 2, seed)
        t_idx = min(len(tris) - 1, bisect.bisect_left(cdf, r0))
        p0, p1, p2, nrm = tris[t_idx]
        w0, w1, w2 = 1.0 - r1, r1 * (1.0 - r2), r1 * r2
        pos = p0 * w0 + p1 * w1 + p2 * w2
        samples.append(((float(pos.x), float(pos.y), float(pos.z)), (float(nrm.x), float(nrm.y), float(nrm.z))))
    return samples


def apply_repeat(context, operation):
    """Execute staged ``repeat``, creating bounded linked/full instances in a single Undo step."""
    params = operation["parameters"]
    source_ref = params.get("source")
    prim_spec = params.get("primitive")
    linked = bool(params.get("instance_of", True))

    source_obj = None
    template_mesh = None
    if source_ref is not None:
        source_obj = context.resolve(source_ref)
        if source_obj.type not in DUPLICABLE:
            raise RefusalError("repeat source must be a mesh, curve, text, empty, camera, or light object", code="VALIDATION")
        anim = source_obj.animation_data
        if anim is not None and (anim.action is not None or len(anim.drivers) or len(anim.nla_tracks)):
            raise RefusalError("repeat ANIMATED_SOURCE: copying animated objects is unsupported", code="UNSUPPORTED")
        base_name = current_name(context.extras, source_ref, source_obj)
    else:
        template_mesh = _build_inline_primitive_mesh(context, prim_spec)
        base_name = prim_spec.get("name", "RepeatItem")

    curve_pts = None
    if params["pattern"] == "ALONG_CURVE" and isinstance(params.get("curve"), str):
        curve_pts = _extract_curve_points(context, params["curve"])
    surf_samples = None
    if params["pattern"] == "ON_SURFACE":
        surf_samples = _sample_surface_points(context, params["surface"], int(params["count"]), int(params.get("seed", 0)))

    try:
        plan = expand_repeat_transforms(params, base_name=base_name, curve_points=curve_pts, surface_samples=surf_samples)
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from err

    created_count = len(plan)
    if created_count > MAX_REPEAT_COUNT:
        raise RefusalError(f"repeat exceeds maximum instance count ({MAX_REPEAT_COUNT})", code="LIMIT_EXCEEDED")
    made = context.extras.get(_BATCH_COPIES, 0) + created_count
    if made > batch_spec.MAX_PROGRAM_COPIES:
        raise RefusalError(
            f"repeat PROGRAM_TOO_LARGE: program would create {made} copies (limit {batch_spec.MAX_PROGRAM_COPIES})",
            code="LIMIT_EXCEEDED",
        )
    if source_obj is not None and created_count > 0:
        eval_v = assert_evaluation_budget(context, source_obj) or 0
        if eval_v * created_count > MAX_OPERATIONS * MAX_EVALUATED_VERTICES:
            raise RefusalError("repeat EVALUATED_TOO_LARGE: copies exceed staged evaluation budget", code="LIMIT_EXCEEDED")

    if bool(params.get("merge")) and created_count > 0:
        return _apply_merged_repeat(context, params, plan, source_obj, template_mesh, prim_spec, base_name)

    planned_names = [entry["name"] for entry in plan]
    if any(entry["alias"] and entry["alias"] in context.aliases for entry in plan):
        raise RefusalError("repeat ALIAS_TAKEN: an instance alias is already defined in this program", code="VALIDATION")

    if source_obj is not None and created_count > 0:
        copies = stage_copy.copy_isolated_batch([source_obj], created_count, context.track_id)
        park_temporary_names(copies, planned=planned_names, extras=context.extras)
    else:
        copies = []
        for idx, entry in enumerate(plan):
            data = template_mesh if (linked or idx == 0) else context.track_id(template_mesh.copy())
            copies.append(context.track_id(bpy.data.objects.new(entry["name"], data)))

    sources_map = _extras(context, "duplicate_sources", {})
    linked_map = _extras(context, "linked_duplicates", {})
    memberships = _extras(context, "memberships", {})
    src_members = list(_membership(context, source_ref)) if source_ref is not None else None
    serial = context.extras.get("repeat_serial", 0) + 1
    context.extras["repeat_serial"] = serial

    created_names, created_aliases = [], []
    low, high = [float("inf")] * 3, [float("-inf")] * 3
    src_basis = source_obj.matrix_basis.copy() if source_obj is not None else None
    for idx, (entry, copy_obj) in enumerate(zip(plan, copies)):
        if source_obj is not None and source_obj.data is not None and not linked:
            data = context.track_id(source_obj.data.copy())
            if getattr(data, "shape_keys", None) is not None:
                context.track_id(data.shape_keys)
            copy_obj.data = data

        alias_str = entry["alias"]
        internal_alias = alias_str or (f"$rep{serial}_{idx}" if source_ref is not None else None)
        if source_obj is not None:
            actual_name = rename_new_object(context, copy_obj, entry["name"], internal_alias, bpy.data.objects.get, requested=False)
        else:
            actual_name = name_created(context, copy_obj, entry["name"], internal_alias, bpy.data.objects.get, requested=False)

        loc, rot_deg, scl = entry["location"], entry["rotation_deg"], entry["scale"]
        copy_obj.rotation_mode = "XYZ"
        if src_basis is not None:
            rep_mat = Matrix.LocRotScale(
                Vector(loc),
                Euler([math.radians(a) for a in rot_deg], "XYZ"),
                Vector(scl),
            )
            copy_obj.matrix_basis = rep_mat @ src_basis
            eff_loc = tuple(copy_obj.location)
        else:
            copy_obj.location = loc
            copy_obj.rotation_euler = Euler([math.radians(a) for a in rot_deg], "XYZ")
            copy_obj.scale = scl
            eff_loc = loc

        if prim_spec is not None and copy_obj.type == "MESH" and (idx == 0 or not linked):
            apply_inline_material(
                context, copy_obj, copy_obj.data, prim_spec.get("material"), prim_spec.get("base_color"), default_name=base_name
            )
        if params.get("parent"):
            apply_inline_parent(context, copy_obj, params["parent"])

        if internal_alias:
            context.add_copy(copy_obj, internal_alias)
            if alias_str:
                created_aliases.append(alias_str)
            if source_ref is not None:
                sources_map[internal_alias] = source_ref
                if linked:
                    linked_map[internal_alias] = source_ref
                memberships[internal_alias] = list(src_members)
        else:
            context.add_object(copy_obj, None)

        if params.get("collection"):
            stage_collection_link(context, params["collection"], internal_alias, actual_name)

        created_names.append(actual_name)
        low = [min(a, b) for a, b in zip(low, eff_loc)]
        high = [max(a, b) for a, b in zip(high, eff_loc)]

    context.extras[_BATCH_COPIES] = made
    bounds = (
        [[round(v, 6) for v in low], [round(v, 6) for v in high]]
        if created_count > 0
        else [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    )
    return {
        "kind": "repeat",
        "target": None,
        "pattern": params["pattern"],
        "created_count": created_count,
        "first_name": created_names[0] if created_names else None,
        "last_name": created_names[-1] if created_names else None,
        "bounds": bounds,
        "aliases": created_aliases,
        "instance_of": linked,
    }


def _apply_merged_repeat(context, params, plan, source_obj, template_mesh, prim_spec, base_name):
    """Combine all repeated mesh instances into one single staged mesh object (avoids N-object bloat)."""
    if source_obj is not None:
        if source_obj.type != "MESH" or source_obj.data is None:
            raise RefusalError("repeat merge=true requires a MESH source or inline primitive", code="VALIDATION")
        src_mesh = source_obj.data
        src_basis = source_obj.matrix_basis.copy()
    else:
        src_mesh = template_mesh
        src_basis = Matrix.Identity(4)
    n = len(plan)
    if (len(src_mesh.vertices) * n > MAX_VERTICES or len(src_mesh.edges) * n > MAX_EDGES
            or len(src_mesh.polygons) * n > MAX_FACES):
        raise RefusalError("repeat merge=true exceeds native single-mesh topology limits", code="LIMIT_EXCEEDED")
    obj_name = str(params.get("name") or base_name or "RepeatMerged")[:63]
    raw_alias = params.get("alias")
    alias = str(raw_alias).lstrip("$").strip() if isinstance(raw_alias, str) and raw_alias.strip() else None
    if alias and f"${alias}" in context.aliases:
        raise RefusalError(f"repeat ALIAS_TAKEN: ${alias} is already defined in this program", code="VALIDATION")
    merged_mesh = context.track_id(bpy.data.meshes.new(obj_name + " Mesh"))
    if source_obj is not None and getattr(src_mesh, "materials", None):
        for mat in src_mesh.materials:
            merged_mesh.materials.append(mat)
    bm = bmesh.new()
    try:
        low, high = [float("inf")] * 3, [float("-inf")] * 3
        for entry in plan:
            loc, rot_deg, scl = entry["location"], entry["rotation_deg"], entry["scale"]
            xform = Matrix.LocRotScale(Vector(loc), Euler([math.radians(a) for a in rot_deg], "XYZ"), Vector(scl)) @ src_basis
            bm_tmp = bmesh.new()
            try:
                bm_tmp.from_mesh(src_mesh)
                bm_tmp.transform(xform)
                vmap = [bm.verts.new(v.co) for v in bm_tmp.verts]
                for f in bm_tmp.faces:
                    try:
                        nf = bm.faces.new([vmap[v.index] for v in f.verts])
                        nf.smooth = f.smooth
                        nf.material_index = f.material_index
                    except ValueError:
                        pass
            finally:
                bm_tmp.free()
            eff = tuple(xform.translation)
            low = [min(a, b) for a, b in zip(low, eff)]
            high = [max(a, b) for a, b in zip(high, eff)]
        bm.normal_update()
        bm.to_mesh(merged_mesh)
        merged_mesh.update()
    finally:
        bm.free()
    obj = context.track_id(bpy.data.objects.new(obj_name, merged_mesh))
    if prim_spec is not None:
        apply_inline_material(context, obj, merged_mesh, prim_spec.get("material"), prim_spec.get("base_color"), default_name=obj_name)
    if params.get("parent"):
        apply_inline_parent(context, obj, params["parent"])
    actual_name = name_created(context, obj, obj_name, f"${alias}" if alias else None, bpy.data.objects.get, requested=bool(params.get("name")))
    context.add_object(obj, alias)
    if params.get("collection"):
        stage_collection_link(context, params["collection"], f"${alias}" if alias else None, actual_name)
    return {
        "kind": "repeat", "target": None, "object": actual_name, "object_type": "MESH", "merged": True,
        "pattern": params["pattern"], "created_count": 1, "instance_count": n,
        "vertices": len(merged_mesh.vertices), "faces": len(merged_mesh.polygons),
        "alias": f"${alias}" if alias else None,
        "bounds": [[round(v, 6) for v in low], [round(v, 6) for v in high]],
    }
