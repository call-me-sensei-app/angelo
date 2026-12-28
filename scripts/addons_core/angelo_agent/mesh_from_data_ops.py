# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged Blender 5.3 kernel for ``mesh_from_data`` plus shared inline post-setup helpers."""

import math

import bmesh
import bpy
from mathutils import Matrix

from . import perf_flags
from .action_context import _check_counts, _readback
from .action_edit_context import _edit_override
from .action_object_management import MASTER_COLLECTION, _extras
from .mesh_fast_build import apply_box_uv_bm, apply_shading_bm, build_mesh_fast
from .mesh_from_data_spec import derive_alias, normalize_mesh_data, parse_material_spec
from .program_names import name_created
from .refusal_codes import RefusalError


def resolve_rotation(params):
    """Return XYZ Euler radians from ``rotation_deg`` (if provided) else ``rotation``."""
    rot_deg = params.get("rotation_deg")
    if rot_deg is not None:
        return [math.radians(float(a)) for a in rot_deg]
    rot = params.get("rotation")
    return [float(a) for a in rot] if rot is not None else [0.0, 0.0, 0.0]


def apply_transform_fields(obj, params):
    """Set object location, XYZ Euler rotation, and scale from canonical params."""
    loc = params.get("location") or [0.0, 0.0, 0.0]
    scale = params.get("scale") or [1.0, 1.0, 1.0]
    obj.location = [float(v) for v in loc]
    obj.rotation_mode = "XYZ"
    obj.rotation_euler = resolve_rotation(params)
    obj.scale = [float(v) for v in scale]


def apply_smart_uv_mesh(context, obj, mesh, uv_name="UVMap"):
    """Run Blender's Smart UV Project on a staged mesh, with deterministic box fallback."""
    if not len(mesh.polygons):
        return None
    layer = mesh.uv_layers.get(uv_name) or mesh.uv_layers.new(name=uv_name)
    mesh.uv_layers.active = layer
    for v in mesh.vertices:
        v.select = True
    for e in mesh.edges:
        e.select = True
    for p in mesh.polygons:
        p.select = True
    try:
        with _edit_override(context, obj):
            if bpy.ops.uv.smart_project.poll():
                res = bpy.ops.uv.smart_project(
                    angle_limit=math.radians(66.0),
                    island_margin=0.02,
                    correct_aspect=True,
                )
                if "FINISHED" in res:
                    return uv_name
    except Exception:
        pass
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        apply_box_uv_bm(bm, uv_name=uv_name)
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()
    return uv_name


def _find_staged_material(context, mat_name):
    defined = context.extras.get("program_materials") or {}
    entry = defined.get(mat_name)
    if entry:
        mat = bpy.data.materials.get(entry.get("id", ""))
        if mat is not None and mat in context.owned_ids:
            return mat
    for obj in list(context.aliases.values()) + list(context.objects.values()):
        for slot in getattr(obj, "material_slots", ()):
            mat = slot.material
            if mat is not None and mat in context.owned_ids and mat.name == mat_name:
                return mat
    return None


def apply_inline_material(context, obj, mesh, material_val, base_color=None, default_name="Angelo_Mat"):
    """Resolve or create a tracked Principled BSDF staged material and bind it to ``mesh``."""
    mat_name, rgba = parse_material_spec(material_val, base_color)
    if mat_name is None and rgba is None:
        return None
    name = mat_name or f"{default_name}_Mat"
    mat = _find_staged_material(context, name) if rgba is None else None
    if mat is None:
        mat = context.track_id(bpy.data.materials.new(name=name))
        mat.use_nodes = True
        tree = mat.node_tree
        if tree is not None:
            context.owned_ids.add(tree)
            bsdf = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None and rgba is not None:
                bsdf.inputs["Base Color"].default_value = rgba
        if rgba is not None:
            mat.diffuse_color = rgba
    if len(mesh.materials) == 0:
        mesh.materials.append(mat)
    else:
        mesh.materials[0] = mat
    if obj.material_slots:
        obj.material_slots[0].material = mat
    return mat.name


def apply_inline_parent(context, obj, parent_ref):
    """Attach ``obj`` under a resolved staged parent without violating staging invariants."""
    if not parent_ref:
        return None
    parent_obj = context.resolve(parent_ref)
    if parent_obj == obj:
        raise RefusalError("An object cannot parent itself", code="VALIDATION")
    obj.parent = parent_obj
    obj.parent_type = "OBJECT"
    obj.matrix_parent_inverse = Matrix.Identity(4)
    return parent_ref


def stage_collection_link(context, col_name, alias_str, committed_name):
    """Record staged collection placement intent so commit links ``obj`` into ``col_name``."""
    if not col_name:
        return None
    known = set(context.extras.get("scene_collections", [])) | {MASTER_COLLECTION}
    created = _extras(context, "created_collections", [])
    if col_name in context.extras.get("linked_collections", ()):
        raise RefusalError(f"Collection {col_name!r} is linked from a read-only library", code="VALIDATION")
    if col_name in context.extras.get("uneditable_collections", {}):
        raise RefusalError(f"Collection {col_name!r} is not editable", code="UNSUPPORTED")
    is_new = col_name not in known and col_name not in created
    if is_new:
        created.append(col_name)
    if alias_str:
        _extras(context, "memberships", {})[alias_str] = [col_name]
        _extras(context, "collections", {}).setdefault(alias_str, []).append(
            {"collection": col_name, "mode": "MOVE", "create": is_new}
        )
    else:
        _extras(context, "named_memberships", {})[committed_name] = [col_name]
    return col_name


def allocate_alias(context, explicit_alias, name):
    """Use explicit alias if given, else derive a unique free alias from ``name``."""
    if explicit_alias:
        return str(explicit_alias).lstrip("$")
    base = derive_alias(name)
    candidate = base
    idx = 2
    while ("$" + candidate) in context.aliases:
        suffix = f"_{idx}"
        candidate = base[: 32 - len(suffix)] + suffix
        idx += 1
    return candidate


def finalize_created_mesh(context, operation, mesh, params, *, default_uv=None, extra_readback=None, auto_alias=False):
    """Attach transform, alias, material, parent, collection, smart UV and return staged readback."""
    obj = context.track_id(bpy.data.objects.new(params["name"], mesh))
    apply_transform_fields(obj, params)
    alias_raw = allocate_alias(context, params.get("alias"), params["name"]) if auto_alias else (
        str(params["alias"]).lstrip("$") if params.get("alias") else None
    )
    context.add_object(obj, alias_raw)
    alias_str = ("$" + alias_raw) if alias_raw else None
    committed_name = name_created(context, obj, params["name"], alias_str, bpy.data.objects.get)

    uv_mode = str(params.get("uv") or "NONE").upper()
    uv_name = default_uv
    if uv_mode == "SMART":
        uv_name = apply_smart_uv_mesh(context, obj, mesh, uv_name=default_uv or "UVMap")

    mat_name = apply_inline_material(
        context, obj, mesh, params.get("material"), params.get("base_color"), default_name=params["name"]
    )
    parent_ref = apply_inline_parent(context, obj, params.get("parent"))
    col_name = stage_collection_link(context, params.get("collection"), alias_str, committed_name)

    extra = {
        "object": committed_name,
        "created": True,
        "alias": alias_str,
    }
    if uv_name:
        extra["uv_map"] = uv_name
    if mat_name:
        extra["material"] = mat_name
    if parent_ref:
        extra["parent"] = parent_ref
    if col_name:
        extra["collection"] = col_name
    if extra_readback:
        extra.update(extra_readback)
    return _readback(obj, operation, **extra)


def apply_mesh_from_data(context, operation):
    """Execute staged ``mesh_from_data`` from pre-validated vertices/edges/faces or BIFROST SHM."""
    params = operation["parameters"]
    uv_mode = str(params.get("uv") or "NONE").upper()
    shade_mode = str(params.get("shade") or "AUTO_SMOOTH").upper()
    bifrost_tok = params.get("bifrost_mesh")
    if bifrost_tok is None and isinstance(params.get("verts"), dict):
        bifrost_tok = params.get("verts")

    if bifrost_tok is not None and perf_flags.mars_bifrost():
        from . import mars_bifrost_ipc
        if mars_bifrost_ipc.is_bifrost_token(bifrost_tok):
            try:
                view = mars_bifrost_ipc.get_mesh(bifrost_tok, unlink=True)
            except (mars_bifrost_ipc.BifrostError, ValueError) as err:
                raise RefusalError(str(err), code="VALIDATION") from err
            with view:
                _check_counts(view.n_verts, 0, view.n_faces)
                mesh = context.track_id(bpy.data.meshes.new(params["name"] + " Mesh"))
                if perf_flags.mars_zero_copy() and uv_mode in ("NONE", "SMART") and (shade_mode in ("SMOOTH", "FLAT") or view.n_faces == 0):
                    from . import mars_zero_copy
                    zc = mars_zero_copy.commit_contiguous_mesh(mesh, view, shade=shade_mode)
                    uv_name = zc.get("uv_map")
                    stats = {"vertices": view.n_verts, "edges": 0, "faces": view.n_faces, "zero_copy": bool(zc.get("zero_copy")), "bifrost_shm": True}
                else:
                    v_list, f_list, _u = view.to_lists()
                    uv_name = build_mesh_fast(
                        mesh, v_list, f_list, edges=[], shade=shade_mode,
                        smooth_angle_deg=params.get("smooth_angle_deg", 35.0),
                        uv_mode=params.get("uv", "NONE"), trusted_unique=True,
                    )
                    stats = {"vertices": len(v_list), "edges": 0, "faces": len(f_list), "bifrost_shm": True}
            return finalize_created_mesh(
                context, operation, mesh, params,
                default_uv=uv_name, extra_readback={"stats": stats}, auto_alias=True,
            )

    try:
        verts, edges, faces, stats = normalize_mesh_data(params)
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from err

    _check_counts(stats["vertices"], stats["edges"], stats["faces"])
    mesh = context.track_id(bpy.data.meshes.new(params["name"] + " Mesh"))
    if perf_flags.mars_zero_copy() and not edges and faces and uv_mode in ("NONE", "SMART") and shade_mode in ("SMOOTH", "FLAT"):
        from . import mars_zero_copy
        zc = mars_zero_copy.commit_contiguous_mesh(mesh, verts, faces, shade=shade_mode)
        uv_name = zc.get("uv_map")
        stats = dict(stats, zero_copy=bool(zc.get("zero_copy")))
    else:
        uv_name = build_mesh_fast(
            mesh, verts, faces, edges=edges,
            shade=params.get("shade", "AUTO_SMOOTH"),
            smooth_angle_deg=params.get("smooth_angle_deg", 35.0),
            uv_mode=params.get("uv", "NONE"),
            trusted_unique=True,
        )

    return finalize_created_mesh(
        context,
        operation,
        mesh,
        params,
        default_uv=uv_name,
        extra_readback={"stats": stats},
        auto_alias=True,
    )
