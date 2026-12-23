# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged Blender 5.3 upsert-by-key kernel for `scene_assemble` (single Undo, strict ownership)."""

import bmesh
import bpy
from mathutils import Matrix, Vector

from .action_budget import _update_stage
from .action_context import _check_counts
from .action_mesh import _pipe, _torus
from .generate_kit_ops import (
    _apply_bm_shading,
    apply_object_transform_deg,
    apply_optional_material,
    create_generated_mesh_data,
    populate_mesh_from_data,
    record_optional_collection,
)
from .program_names import name_created
from .refusal_codes import RefusalError
from .scene_assemble_spec import (
    ASSEMBLY_KEY_PROP,
    ASSEMBLY_MANIFEST_PROP,
    ASSEMBLY_ROOT_PROP,
    ASSEMBLY_VERSION,
    ASSEMBLY_VERSION_PROP,
    GENERATED_FINGERPRINT_PROP,
    SPEC_FINGERPRINT_PROP,
    compute_state_fingerprint,
    expand_assembly_parts,
    reconcile_assembly_plan,
    scene_assemble_references,
)


_ASM_GEN_FP_PROP = "_angelo_assembly_generated_fp"
_ASM_SPEC_FP_PROP = "_angelo_assembly_spec_fp"


def _object_state_fingerprint(obj):
    verts, faces = [], []
    if obj.type == "MESH" and obj.data is not None:
        mesh = obj.data
        verts = [(v.co.x, v.co.y, v.co.z) for v in mesh.vertices]
        faces = [tuple(poly.vertices) for poly in mesh.polygons]
    mats = [sl.material.name for sl in getattr(obj, "material_slots", ()) if sl.material is not None]
    mods = [f"{m.type}:{m.name}" for m in getattr(obj, "modifiers", ())]
    return compute_state_fingerprint(verts, faces, obj.location, obj.rotation_euler, obj.scale, mats, mods)


def _collect_existing_objects(context, assembly_id):
    """Snapshot staged + scene objects with provenance metadata and live fingerprints."""
    seen_ptrs = set()
    entries = []
    handle_to_obj = {}
    asm_live = context.extras.get("v330_assembly_live") or {}

    def _add(handle, obj):
        ptr = obj.as_pointer()
        if ptr in seen_ptrs:
            return
        seen_ptrs.add(ptr)
        a_root = obj.get(ASSEMBLY_ROOT_PROP)
        a_key = obj.get(ASSEMBLY_KEY_PROP)
        is_owned = (a_root == assembly_id)
        live_meta = asm_live.get(handle) if isinstance(asm_live, dict) else None
        live_name = (
            (context.extras.get("live_names") or {}).get(handle)
            or (live_meta.get("name") if isinstance(live_meta, dict) else None)
            or obj.name
        )
        entries.append({
            "handle": handle,
            "name": live_name,
            "is_root": is_owned and not a_key and obj.type == "EMPTY",
            "assembly_root": a_root,
            "assembly_key": a_key,
            "stored_fingerprint": (obj.get(_ASM_GEN_FP_PROP) or obj.get(GENERATED_FINGERPRINT_PROP)) if is_owned else None,
            "current_fingerprint": _object_state_fingerprint(obj) if (is_owned and a_key) else None,
            "stored_spec_hash": (obj.get(_ASM_SPEC_FP_PROP) or obj.get(SPEC_FINGERPRINT_PROP)) if is_owned else None,
        })
        handle_to_obj[handle] = obj

    pruned_raw = context.extras.get("v330_assembly_prunes") or ()
    pruned_set = {it["handle"] if isinstance(it, dict) else it for it in pruned_raw}
    deleted_set = set(context.extras.get("deleted") or ()) | pruned_set
    for handle, obj in getattr(context, "objects", {}).items():
        if handle not in deleted_set:
            _add(handle, obj)
    for alias, obj in getattr(context, "aliases", {}).items():
        if alias not in deleted_set:
            _add(alias, obj)
    if isinstance(asm_live, dict):
        for handle, val in asm_live.items():
            if handle in deleted_set or handle in handle_to_obj:
                continue
            obj = (
                bpy.data.objects.get(val) if isinstance(val, str)
                else (val.get("object") or (bpy.data.objects.get(val["name"]) if val.get("name") else None) if isinstance(val, dict) else val)
            )
            if obj is not None and hasattr(obj, "as_pointer"):
                _add(handle, obj)
    for obj in getattr(context.scene, "objects", ()):
        _add(f"scene:{obj.name}", obj)
    return entries, handle_to_obj


def _build_primitive_mesh(context, name, primitive, params, shade):
    """Build a tracked primitive mesh datablock for a scene_assemble part."""
    p = params or {}
    mesh = context.track_id(bpy.data.meshes.new(name + " Mesh"))
    bm = bmesh.new()
    try:
        if primitive == "CUBE":
            bmesh.ops.create_cube(bm, size=float(p.get("size", 2.0)))
        elif primitive == "UV_SPHERE":
            bmesh.ops.create_uvsphere(bm, u_segments=int(p.get("segments", 24)), v_segments=int(p.get("rings", 12)),
                                      radius=float(p.get("radius", 1.0)))
        elif primitive == "ICO_SPHERE":
            bmesh.ops.create_icosphere(bm, subdivisions=int(p.get("subdivisions", 2)), radius=float(p.get("radius", 1.0)))
        elif primitive in ("CYLINDER", "CONE"):
            rad = float(p.get("radius", 1.0))
            bmesh.ops.create_cone(
                bm, cap_ends=bool(p.get("cap_ends", True)), cap_tris=False,
                segments=int(p.get("segments", p.get("vertices", 24))), radius1=rad,
                radius2=rad if primitive == "CYLINDER" else float(p.get("radius_top", 0.0)),
                depth=float(p.get("depth", 2.0)),
            )
        elif primitive in ("PLANE", "GRID"):
            nx = 1 if primitive == "PLANE" else int(p.get("x_segments", 8))
            ny = 1 if primitive == "PLANE" else int(p.get("y_segments", 8))
            sz = float(p.get("size", 2.0))
            grid = [[bm.verts.new(((i / nx - 0.5) * sz, (j / ny - 0.5) * sz, 0.0)) for i in range(nx + 1)]
                    for j in range(ny + 1)]
            for j in range(ny):
                for i in range(nx):
                    bm.faces.new((grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i]))
        elif primitive == "CIRCLE":
            bmesh.ops.create_circle(bm, cap_ends=bool(p.get("fill", False)), cap_tris=False,
                                    segments=int(p.get("segments", p.get("vertices", 24))), radius=float(p.get("radius", 1.0)))
        elif primitive == "TORUS":
            _torus(bm, {
                "major_radius": float(p.get("major_radius", 1.0)),
                "minor_radius": float(p.get("minor_radius", 0.25)),
                "major_segments": int(p.get("major_segments", 32)),
                "minor_segments": int(p.get("minor_segments", 12)),
            })
        elif primitive == "PIPE":
            _pipe(bm, {
                "outer_radius": float(p.get("outer_radius", 1.0)),
                "inner_radius": float(p.get("inner_radius", 0.8)),
                "depth": float(p.get("depth", 2.0)),
                "segments": int(p.get("segments", 24)),
            })
        else:
            raise RefusalError(f"scene_assemble unsupported primitive {primitive!r}", code="VALIDATION")
        bm.normal_update()
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        _apply_bm_shading(bm, shade)
        _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()
    return mesh


def _build_part_mesh(context, part):
    kind = part["source_kind"]
    if kind == "EMPTY":
        return None
    if kind == "PRIMITIVE":
        return _build_primitive_mesh(context, part["name"], part["primitive"], part["params"], part["shade"])
    if kind == "GENERATOR":
        kp = part["params"] or {}
        sd = int(kp["seed"]) if kp.get("seed") is not None else 42
        mesh, _ = create_generated_mesh_data(
            context, part["name"], part["generator"], kp, seed=sd, shade=part["shade"],
        )
        return mesh
    if kind == "MESH_DATA":
        md = part["mesh_data"]
        mesh = context.track_id(bpy.data.meshes.new(part["name"] + " Mesh"))
        populate_mesh_from_data(mesh, md["verts"], md["faces"], md.get("uvs"), shade=part["shade"])
        return mesh
    raise RefusalError(f"scene_assemble unsupported part source_kind {kind!r}", code="VALIDATION")


def _apply_part_modifiers(obj, modifiers):
    if obj.type != "MESH":
        return
    keep_names = set()
    for spec in modifiers or ():
        mtype = str(spec["type"]).upper()
        mname = spec.get("name") or f"Angelo {mtype.title()}"
        keep_names.add(mname)
        mod = obj.modifiers.get(mname)
        if mod is None or mod.type != mtype:
            if mod is not None:
                obj.modifiers.remove(mod)
            try:
                mod = obj.modifiers.new(mname, mtype)
            except (TypeError, RuntimeError) as err:
                raise RefusalError(f"scene_assemble modifier {mtype!r} failed: {err}", code="VALIDATION") from err
        rna_props = mod.bl_rna.properties if hasattr(mod, "bl_rna") else {}
        for k, v in (spec.get("settings") or {}).items():
            if hasattr(mod, k):
                prop = rna_props.get(k) if hasattr(rna_props, "get") else None
                if prop is not None and prop.type == "INT" and isinstance(v, float) and v.is_integer():
                    v = int(v)
                try:
                    setattr(mod, k, v)
                except (TypeError, ValueError, AttributeError) as err:
                    raise RefusalError(f"scene_assemble modifier {mtype}.{k} invalid: {err}", code="VALIDATION") from err
    for mod in list(obj.modifiers):
        if mod.name not in keep_names:
            obj.modifiers.remove(mod)


def _stamp_member(context, obj, handle, assembly_id, part):
    fp = _object_state_fingerprint(obj)
    props = {
        ASSEMBLY_ROOT_PROP: assembly_id,
        ASSEMBLY_KEY_PROP: part["full_key"],
        SPEC_FINGERPRINT_PROP: part["spec_hash"],
        GENERATED_FINGERPRINT_PROP: fp,
        _ASM_SPEC_FP_PROP: part["spec_hash"],
        _ASM_GEN_FP_PROP: fp,
    }
    for k, v in props.items():
        obj[k] = v
    context.extras.setdefault("v330_assembly_props", {})[handle] = props


def _release_staged_mesh(context, obj):
    mesh = obj.data if getattr(obj, "type", None) == "MESH" else None
    if obj in getattr(context, "created_ids", ()):
        context.untrack_id(obj)
        try:
            bpy.data.objects.remove(obj, do_unlink=True)
        except Exception:
            pass
    if mesh is not None and mesh in getattr(context, "created_ids", ()) and getattr(mesh, "users", 0) == 0:
        context.untrack_id(mesh)
        try:
            bpy.data.meshes.remove(mesh)
        except Exception:
            pass


def _world_aabb(obj):
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box] if getattr(obj, "bound_box", None) else [obj.matrix_world.translation]
    lo = [round(min(c[i] for c in corners), 6) for i in range(3)]
    hi = [round(max(c[i] for c in corners), 6) for i in range(3)]
    return [lo, hi]


def apply_scene_assemble(context, operation):
    """Execute declarative upsert-by-key `scene_assemble` on private StagedActionContext."""
    params = operation["parameters"]
    assembly_id = params["assembly_id"]
    refs = scene_assemble_references(operation)
    if refs:
        _update_stage(context)
    ext_bounds = {}
    for ref in refs:
        ext_obj = context.resolve(ref)
        ext_bounds[ref] = _world_aabb(ext_obj)
    try:
        ordered_parts, _ = expand_assembly_parts(
            assembly_id, params.get("defs") or {}, params["parts"], external_bounds=ext_bounds,
            root_location=params["location"], root_rotation_deg=params["rotation_deg"], root_scale=params["scale"],
        )
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from err

    existing_entries, handle_to_obj = _collect_existing_objects(context, assembly_id)
    plan = reconcile_assembly_plan(
        assembly_id,
        ordered_parts,
        existing_entries,
        mode=params["mode"],
        prune=bool(params["prune"]),
        strict_names=bool(params["strict_names"]),
        force_overwrite_modified=bool(params["force_overwrite_modified"]),
    )
    if not plan["ok"]:
        raise RefusalError(
            f"scene_assemble {plan['error_code']}: {plan['error_message']}",
            code="VALIDATION",
        )

    writes = {}
    root_props = {
        ASSEMBLY_ROOT_PROP: assembly_id,
        ASSEMBLY_VERSION_PROP: ASSEMBLY_VERSION,
        ASSEMBLY_MANIFEST_PROP: plan["manifest"],
    }
    if plan["root_action"] == "REUSE" and plan["root_existing"] is not None:
        root_handle = plan["root_existing"]["handle"]
        root_obj = handle_to_obj[root_handle]
        root_name = plan["root_existing"]["name"]
        if params.get("alias"):
            alias_ref = "$" + str(params["alias"]).lstrip("$")
            if alias_ref in context.aliases and context.aliases[alias_ref] != root_obj:
                raise RefusalError(f"scene_assemble ALIAS_TAKEN: alias {alias_ref!r} is already defined", code="VALIDATION")
            context.aliases[alias_ref] = root_obj
        prev_manifest = root_obj.get(ASSEMBLY_MANIFEST_PROP)
        prev_xf = (tuple(root_obj.location), tuple(root_obj.rotation_euler), tuple(root_obj.scale))
        if root_obj in context.owned_ids:
            apply_object_transform_deg(root_obj, params["location"], params["rotation_deg"], params["scale"])
            for k, v in root_props.items():
                root_obj[k] = v
            new_xf = (tuple(root_obj.location), tuple(root_obj.rotation_euler), tuple(root_obj.scale))
        else:
            new_xf = (
                tuple(float(v) for v in params["location"]),
                tuple(float(v) * 0.017453292519943295 for v in params["rotation_deg"]),
                tuple(float(v) for v in params["scale"]),
            )
        root_changed = (prev_manifest != plan["manifest"] or any(
            abs(a - b) > 1e-6 for pair in zip(prev_xf, new_xf) for a, b in zip(*pair)
        ))
        if root_changed:
            context.extras.setdefault("v330_assembly_props", {})[root_handle] = root_props
            if not root_handle.startswith("$") and not root_handle.startswith("scene:"):
                writes[root_handle] = ["object", "transforms"]
    else:
        root_wanted = f"Assembly_{assembly_id}"[:63]
        root_obj = context.track_id(bpy.data.objects.new(root_wanted, None))
        root_obj.empty_display_type = "PLAIN_AXES"
        root_obj.empty_display_size = 0.5
        context.add_object(root_obj, params.get("alias"))
        alias = ("$" + params["alias"]) if params.get("alias") else None
        root_name = name_created(context, root_obj, root_wanted, alias, bpy.data.objects.get)
        record_optional_collection(context, alias, root_name, params.get("collection"))
        root_handle = alias or root_name
        apply_object_transform_deg(root_obj, params["location"], params["rotation_deg"], params["scale"])
        for k, v in root_props.items():
            root_obj[k] = v
        context.extras.setdefault("v330_assembly_props", {})[root_handle] = root_props

    update_map = {item["part"]["key"]: item["existing"] for item in plan["update"]}
    reuse_map = {item["part"]["key"]: item["existing"] for item in plan["reuse"]}
    colliding_names = {c["name"] for c in plan["name_collisions"]}

    created_keys, updated_keys, reused_keys, pruned_keys = [], [], [], []
    key_to_obj, key_to_handle = {}, {}
    parents_map = context.extras.setdefault("v330_assembly_parents", {})

    for part in ordered_parts:
        k = part["key"]
        parent_obj = key_to_obj.get(part["parent_key"], root_obj) if part.get("parent_key") else root_obj
        parent_handle = key_to_handle.get(part["parent_key"], root_handle) if part.get("parent_key") else root_handle
        col = part.get("collection") or params.get("collection")

        if k in reuse_map:
            ex = reuse_map[k]
            obj = handle_to_obj[ex["handle"]]
            key_to_obj[k], key_to_handle[k] = obj, ex["handle"]
            reused_keys.append(k)
            continue

        if k in update_map:
            ex = update_map[k]
            obj = handle_to_obj[ex["handle"]]
            if obj not in context.owned_ids:
                raise RefusalError(
                    f"scene_assemble UNSTAGED_MEMBER: owned member {ex['name']!r} must be admitted to stage to update",
                    code="STALE_DEPENDENCY",
                )
            new_mesh = _build_part_mesh(context, part)
            if new_mesh is not None and obj.type == "MESH":
                old_mesh = obj.data
                obj.data = new_mesh
                if old_mesh is not None and old_mesh != new_mesh and old_mesh in context.created_ids and old_mesh.users == 0:
                    context.untrack_id(old_mesh)
                    bpy.data.meshes.remove(old_mesh)
            apply_object_transform_deg(obj, part["location"], part["rotation_deg"], part["scale"])
            obj.parent = parent_obj
            obj.matrix_parent_inverse = Matrix.Identity(4)
            apply_optional_material(context, obj, part.get("material"))
            _apply_part_modifiers(obj, part.get("modifiers"))
            _stamp_member(context, obj, ex["handle"], assembly_id, part)
            parents_map[ex["handle"]] = parent_handle
            key_to_obj[k], key_to_handle[k] = obj, ex["handle"]
            updated_keys.append(k)
            if not ex["handle"].startswith("$") and not ex["handle"].startswith("scene:"):
                writes[ex["handle"]] = ["object", "mesh", "transforms", "modifiers", "materials"]
            continue

        # CREATE
        mesh = _build_part_mesh(context, part)
        wanted = f"{part['name']}_asm"[:63] if (part["name"] in colliding_names and not params["strict_names"]) else part["name"]
        obj = context.track_id(bpy.data.objects.new(wanted, mesh))
        if mesh is None:
            obj.empty_display_type = "PLAIN_AXES"
        apply_object_transform_deg(obj, part["location"], part["rotation_deg"], part["scale"])
        obj.parent = parent_obj
        obj.matrix_parent_inverse = Matrix.Identity(4)
        apply_optional_material(context, obj, part.get("material"))
        _apply_part_modifiers(obj, part.get("modifiers"))
        context.add_object(obj, None)
        committed = name_created(context, obj, wanted, None, bpy.data.objects.get, requested=bool(params["strict_names"]))
        record_optional_collection(context, None, committed, col)
        _stamp_member(context, obj, committed, assembly_id, part)
        parents_map[committed] = parent_handle
        key_to_obj[k], key_to_handle[k] = obj, committed
        created_keys.append(k)

    prunes = context.extras.setdefault("v330_assembly_prunes", [])
    for ex in plan["prune"]:
        handle, obj = ex["handle"], handle_to_obj[ex["handle"]]
        staged_for_delete = False
        if handle.startswith("$"):
            from .program_temporaries import consume
            consume(context, handle, "scene_assemble")
            staged_for_delete = True
        elif not handle.startswith("scene:"):
            if not any((it["handle"] if isinstance(it, dict) else it) == handle for it in prunes):
                prunes.append({"handle": handle, "assembly_id": assembly_id})
            staged_for_delete = True
        elif obj in context.owned_ids:
            staged_for_delete = True
        if staged_for_delete:
            if obj in context.owned_ids:
                if obj.name in context.collection.objects:
                    context.collection.objects.unlink(obj)
                _release_staged_mesh(context, obj)
            pruned_keys.append(ex["assembly_key"])

    _update_stage(context)
    result = {
        "kind": "scene_assemble", "assembly_id": assembly_id, "root": root_name, "manifest": plan["manifest"],
        "created": created_keys, "updated": updated_keys, "reused": reused_keys, "pruned": pruned_keys,
        "conflicts": plan["conflicts"], "part_bounds": {k: _world_aabb(o) for k, o in key_to_obj.items()},
    }
    if writes:
        result["writes"] = writes
    return result
